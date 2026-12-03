#![windows_subsystem = "windows"]

use std::fs;
use std::path::PathBuf;
use std::ptr::null_mut;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use windows_sys::Win32::Foundation::{COLORREF, HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows_sys::Win32::Graphics::Gdi::{
    BeginPaint, BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen,
    CreateSolidBrush, DeleteDC, DeleteObject, DrawTextW, Ellipse, EndPaint, FillRect,
    InvalidateRect, LineTo, MoveToEx, RoundRect, SelectObject, SetBkMode, SetTextColor,
    DT_CENTER, DT_LEFT, DT_SINGLELINE, DT_VCENTER, HDC, PAINTSTRUCT, PS_SOLID, SRCCOPY,
    TRANSPARENT,
};
use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
    RegisterHotKey, ReleaseCapture, MOD_ALT, VK_ESCAPE, VK_SPACE,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetMessageW, GetSystemMetrics,
    KillTimer, PostQuitMessage, RegisterClassExW, SendMessageW, SetLayeredWindowAttributes,
    SetTimer, SetWindowPos, ShowWindow, CS_HREDRAW, CS_VREDRAW, LWA_COLORKEY, MSG, SC_MOVE,
    SM_CXSCREEN, SWP_NOZORDER, SW_SHOW, WM_DESTROY, WM_HOTKEY, WM_KEYDOWN, WM_LBUTTONDOWN,
    WM_PAINT, WM_SYSCOMMAND, WM_TIMER, WNDCLASSEXW, WS_EX_LAYERED, WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST, WS_POPUP,
};

// ---------------------------------------------------------------------------
// Constants & Colors (BGR format for Win32 COLORREF: 0x00BBGGRR)
// ---------------------------------------------------------------------------

const COLOR_KEY: COLORREF = 0x00010101;       // DWM transparent key
const COLOR_BG_PILL: COLORREF = 0x00180B0D;   // #0D0B18 in BGR
const COLOR_BORDER: COLORREF = 0x0044222A;    // #2A2244 in BGR
const COLOR_BADGE: COLORREF = 0x00ED3A7C;     // #7C3AED in BGR
const COLOR_TEXT: COLORREF = 0x00F9F5F1;      // #F1F5F9 in BGR
const COLOR_MUTED: COLORREF = 0x00B8A394;     // #94A3B8 in BGR
const COLOR_WHITE: COLORREF = 0x00FFFFFF;

struct Swatch {
    name: &'static str,
    color: COLORREF,
    hex: &'static str,
}

const SWATCHES: [Swatch; 7] = [
    Swatch { name: "Violet",  color: 0x00FA8BA7, hex: "#A78BFA" },
    Swatch { name: "Cyan",    color: 0x00F8BD38, hex: "#38BDF8" },
    Swatch { name: "Emerald", color: 0x0099D334, hex: "#34D399" },
    Swatch { name: "Amber",   color: 0x0024BFFB, hex: "#FBBF24" },
    Swatch { name: "Rose",    color: 0x00B672F4, hex: "#F472B6" },
    Swatch { name: "Crimson", color: 0x007171F8, hex: "#F87171" },
    Swatch { name: "White",   color: 0x00FFFFFF, hex: "#FFFFFF" },
];

#[derive(Serialize, Deserialize)]
struct IslandSettings {
    wave_color_hex: String,
}

fn get_settings_path() -> PathBuf {
    let mut p = dirs_home().unwrap_or_else(|| PathBuf::from("."));
    p.push(".makima");
    p.push("island_settings.json");
    p
}

fn dirs_home() -> Option<PathBuf> {
    std::env::var_os("USERPROFILE").map(PathBuf::from)
}

fn load_saved_color_index() -> usize {
    let path = get_settings_path();
    if let Ok(content) = fs::read_to_string(&path) {
        if let Ok(settings) = serde_json::from_str::<IslandSettings>(&content) {
            for (idx, sw) in SWATCHES.iter().enumerate() {
                if sw.hex.eq_ignore_ascii_case(&settings.wave_color_hex) {
                    return idx;
                }
            }
        }
    }
    0 // Default to Violet
}

fn save_color_index(idx: usize) {
    let path = get_settings_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let hex = SWATCHES[idx].hex.to_string();
    let settings = IslandSettings { wave_color_hex: hex };
    if let Ok(json) = serde_json::to_string_pretty(&settings) {
        let _ = fs::write(&path, json);
    }
}

// ---------------------------------------------------------------------------
// Global Island State
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    Idle,
    Listening,
    Thinking,
}

struct AppState {
    state: State,
    color_idx: usize,
    width: i32,
    height: i32,
    wave_time: f32,
    smoothed_volume: f32,
    last_interaction: Instant,
}

static APP: Mutex<Option<AppState>> = Mutex::new(None);
static GLOBAL_HWND: AtomicU32 = AtomicU32::new(0);

const IDLE_W: i32 = 330;
const IDLE_H: i32 = 52;
const EXPANDED_W: i32 = 480;
const EXPANDED_H: i32 = 76;

// ---------------------------------------------------------------------------
// Win32 Window Procedure
// ---------------------------------------------------------------------------

unsafe extern "system" fn wnd_proc(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    match msg {
        WM_PAINT => {
            let mut ps: PAINTSTRUCT = std::mem::zeroed();
            let hdc = BeginPaint(hwnd, &mut ps);

            let (state, color_idx, w, h, wave_time, vol) = {
                let lock = APP.lock().unwrap();
                if let Some(ref s) = *lock {
                    (s.state, s.color_idx, s.width, s.height, s.wave_time, s.smoothed_volume)
                } else {
                    (State::Idle, 0, IDLE_W, IDLE_H, 0.0, 0.0)
                }
            };

            paint_island(hdc, state, color_idx, w, h, wave_time, vol);
            EndPaint(hwnd, &mut ps);
            0
        }

        WM_LBUTTONDOWN => {
            let x = (lparam & 0xFFFF) as i32;
            let y = ((lparam >> 16) & 0xFFFF) as i32;

            let mut state_changed = false;
            let mut new_w = IDLE_W;
            let mut new_h = IDLE_H;

            {
                let mut lock = APP.lock().unwrap();
                if let Some(ref mut app) = *lock {
                    if app.state == State::Listening {
                        // Check if click landed on a color swatch
                        let swatch_start_x = app.width - (SWATCHES.len() as i32 * 17) - 16;
                        let cy = app.height / 2;
                        let mut hit_swatch = false;

                        for (i, _) in SWATCHES.iter().enumerate() {
                            let sx = swatch_start_x + (i as i32 * 17);
                            let dx = x - sx;
                            let dy = y - cy;
                            if dx * dx + dy * dy <= 49 {
                                app.color_idx = i;
                                save_color_index(i);
                                app.last_interaction = Instant::now();
                                hit_swatch = true;
                                break;
                            }
                        }

                        if hit_swatch {
                            InvalidateRect(hwnd, null_mut(), 0);
                            return 0;
                        }

                        // Otherwise: clicking anywhere on the listening pill IMMEDIATELY collapses to idle
                        app.state = State::Idle;
                        app.width = IDLE_W;
                        app.height = IDLE_H;
                        new_w = IDLE_W;
                        new_h = IDLE_H;
                        state_changed = true;
                    } else if app.state == State::Idle {
                        // In idle: clicking anywhere starts listening
                        app.state = State::Listening;
                        app.width = EXPANDED_W;
                        app.height = EXPANDED_H;
                        app.last_interaction = Instant::now();
                        new_w = EXPANDED_W;
                        new_h = EXPANDED_H;
                        state_changed = true;
                    }
                }
            }

            if state_changed {
                let screen_w = GetSystemMetrics(SM_CXSCREEN);
                let pos_x = (screen_w - new_w) / 2;
                SetWindowPos(hwnd, null_mut(), pos_x, 12, new_w, new_h, SWP_NOZORDER);
                InvalidateRect(hwnd, null_mut(), 0);
            } else {
                ReleaseCapture();
                SendMessageW(hwnd, WM_SYSCOMMAND, (SC_MOVE | 2) as usize, 0);
            }
            0
        }

        WM_KEYDOWN => {
            if wparam == VK_ESCAPE as usize {
                let mut lock = APP.lock().unwrap();
                if let Some(ref mut app) = *lock {
                    app.state = State::Idle;
                    app.width = IDLE_W;
                    app.height = IDLE_H;
                }
                let screen_w = GetSystemMetrics(SM_CXSCREEN);
                let pos_x = (screen_w - IDLE_W) / 2;
                SetWindowPos(hwnd, null_mut(), pos_x, 12, IDLE_W, IDLE_H, SWP_NOZORDER);
                InvalidateRect(hwnd, null_mut(), 0);
            } else if wparam == VK_SPACE as usize {
                let (new_w, new_h) = {
                    let mut lock = APP.lock().unwrap();
                    let app = lock.as_mut().unwrap();
                    if app.state == State::Idle {
                        app.state = State::Listening;
                        app.width = EXPANDED_W;
                        app.height = EXPANDED_H;
                        app.last_interaction = Instant::now();
                        (EXPANDED_W, EXPANDED_H)
                    } else {
                        app.state = State::Idle;
                        app.width = IDLE_W;
                        app.height = IDLE_H;
                        (IDLE_W, IDLE_H)
                    }
                };
                let screen_w = GetSystemMetrics(SM_CXSCREEN);
                let pos_x = (screen_w - new_w) / 2;
                SetWindowPos(hwnd, null_mut(), pos_x, 12, new_w, new_h, SWP_NOZORDER);
                InvalidateRect(hwnd, null_mut(), 0);
            }
            0
        }

        WM_HOTKEY => {
            let (new_w, new_h) = {
                let mut lock = APP.lock().unwrap();
                let app = lock.as_mut().unwrap();
                if app.state == State::Idle {
                    app.state = State::Listening;
                    app.width = EXPANDED_W;
                    app.height = EXPANDED_H;
                    app.last_interaction = Instant::now();
                    (EXPANDED_W, EXPANDED_H)
                } else {
                    app.state = State::Idle;
                    app.width = IDLE_W;
                    app.height = IDLE_H;
                    (IDLE_W, IDLE_H)
                }
            };
            let screen_w = GetSystemMetrics(SM_CXSCREEN);
            let pos_x = (screen_w - new_w) / 2;
            SetWindowPos(hwnd, null_mut(), pos_x, 12, new_w, new_h, SWP_NOZORDER);
            InvalidateRect(hwnd, null_mut(), 0);
            0
        }

        WM_TIMER => {
            let mut should_collapse = false;
            {
                let mut lock = APP.lock().unwrap();
                if let Some(ref mut app) = *lock {
                    if app.state == State::Listening {
                        app.wave_time += 0.25;

                        // Auto-silence timeout: after 10s of no action, collapse to idle
                        if app.last_interaction.elapsed() > Duration::from_secs(10) {
                            app.state = State::Idle;
                            app.width = IDLE_W;
                            app.height = IDLE_H;
                            should_collapse = true;
                        }
                    }
                }
            }

            if should_collapse {
                let screen_w = GetSystemMetrics(SM_CXSCREEN);
                let pos_x = (screen_w - IDLE_W) / 2;
                SetWindowPos(hwnd, null_mut(), pos_x, 12, IDLE_W, IDLE_H, SWP_NOZORDER);
            }

            InvalidateRect(hwnd, null_mut(), 0);
            0
        }

        WM_DESTROY => {
            KillTimer(hwnd, 1);
            PostQuitMessage(0);
            0
        }

        _ => DefWindowProcW(hwnd, msg, wparam, lparam),
    }
}

// ---------------------------------------------------------------------------
// Double-Buffered Native GDI Drawing
// ---------------------------------------------------------------------------

unsafe fn paint_island(
    hdc: HDC,
    state: State,
    color_idx: usize,
    width: i32,
    height: i32,
    wave_time: f32,
    vol: f32,
) {
    let mem_dc = CreateCompatibleDC(hdc);
    let mem_bmp = CreateCompatibleBitmap(hdc, width, height);
    let old_bmp = SelectObject(mem_dc, mem_bmp);

    // 1. Fill entire canvas with COLOR_KEY (DWM transparent key)
    let key_brush = CreateSolidBrush(COLOR_KEY);
    let rect = RECT { left: 0, top: 0, right: width, bottom: height };
    FillRect(mem_dc, &rect, key_brush);
    DeleteObject(key_brush);

    // 2. Draw Rounded Obsidian Pill
    let pill_brush = CreateSolidBrush(COLOR_BG_PILL);
    let border_pen = CreatePen(PS_SOLID, 1, COLOR_BORDER);
    let old_brush = SelectObject(mem_dc, pill_brush);
    let old_pen = SelectObject(mem_dc, border_pen);

    let corner_r = if height <= 54 { 46 } else { 56 };
    RoundRect(mem_dc, 2, 2, width - 2, height - 2, corner_r, corner_r);

    // 3. Draw Violet "M" Badge
    let badge_brush = CreateSolidBrush(COLOR_BADGE);
    SelectObject(mem_dc, badge_brush);
    let badge_cy = height / 2;
    let badge_cx = 26;
    let br = 13;
    Ellipse(mem_dc, badge_cx - br, badge_cy - br, badge_cx + br, badge_cy + br);

    // M Badge Text
    SetBkMode(mem_dc, TRANSPARENT as i32);
    SetTextColor(mem_dc, COLOR_WHITE);
    let font_bold = create_native_font(15, true);
    let old_font = SelectObject(mem_dc, font_bold);

    let mut badge_rect = RECT {
        left: badge_cx - br,
        top: badge_cy - br - 1,
        right: badge_cx + br,
        bottom: badge_cy + br,
    };
    let m_str: Vec<u16> = "M\0".encode_utf16().collect();
    DrawTextW(mem_dc, m_str.as_ptr(), 1, &mut badge_rect, DT_CENTER | DT_VCENTER | DT_SINGLELINE);

    let wave_color = SWATCHES[color_idx].color;

    // 4. Draw State Contents
    match state {
        State::Idle => {
            let font_reg = create_native_font(14, false);
            SelectObject(mem_dc, font_reg);
            SetTextColor(mem_dc, COLOR_MUTED);

            let mut txt_rect = RECT {
                left: badge_cx + 22,
                top: 0,
                right: width - 35,
                bottom: height,
            };
            let prompt_str: Vec<u16> = "Ask Makima anything...\0".encode_utf16().collect();
            DrawTextW(mem_dc, prompt_str.as_ptr(), -1, &mut txt_rect, DT_LEFT | DT_VCENTER | DT_SINGLELINE);
            DeleteObject(font_reg);

            // Right breathing dot in current wave color
            let dot_brush = CreateSolidBrush(wave_color);
            SelectObject(mem_dc, dot_brush);
            let dcx = width - 24;
            let dcy = badge_cy;
            Ellipse(mem_dc, dcx - 4, dcy - 4, dcx + 4, dcy + 4);
            DeleteObject(dot_brush);
        }

        State::Listening => {
            let num_bars = 15;
            let bar_w = 4;
            let bar_gap = 5;
            let start_x = badge_cx + 24;
            let wave_cy = height / 2;

            let wave_pen = CreatePen(PS_SOLID, bar_w, wave_color);
            SelectObject(mem_dc, wave_pen);

            for i in 0..num_bars {
                let bx = start_x + (i as i32 * (bar_w + bar_gap));
                let dist = (i as f32 - (num_bars as f32 / 2.0)).abs();
                let bell = (-dist * dist / 14.0).exp();

                let h_val = if vol > 0.05 {
                    let s1 = (wave_time * 2.4 + (i as f32 * 0.45)).sin();
                    let s2 = (wave_time * 1.2 - (i as f32 * 0.3)).cos();
                    let harm = (s1 * 0.7 + s2 * 0.3).abs();
                    (harm * vol * 44.0 * bell + 4.0).max(4.0) as i32
                } else {
                    4 // Flat resting baseline dots in silence!
                };

                MoveToEx(mem_dc, bx, wave_cy - h_val / 2, null_mut());
                LineTo(mem_dc, bx, wave_cy + h_val / 2);
            }
            DeleteObject(wave_pen);

            // Color Swatches on Right
            let swatch_start_x = width - (SWATCHES.len() as i32 * 17) - 16;
            for (i, sw) in SWATCHES.iter().enumerate() {
                let sx = swatch_start_x + (i as i32 * 17);
                let sy = wave_cy;
                let is_active = i == color_idx;

                if is_active {
                    let halo_pen = CreatePen(PS_SOLID, 1, COLOR_WHITE);
                    SelectObject(mem_dc, halo_pen);
                    Ellipse(mem_dc, sx - 7, sy - 7, sx + 7, sy + 7);
                    DeleteObject(halo_pen);
                }

                let sw_brush = CreateSolidBrush(sw.color);
                SelectObject(mem_dc, sw_brush);
                let r = if is_active { 5 } else { 4 };
                Ellipse(mem_dc, sx - r, sy - r, sx + r, sy + r);
                DeleteObject(sw_brush);
            }
        }

        State::Thinking => {
            let font_bold = create_native_font(13, true);
            SelectObject(mem_dc, font_bold);
            SetTextColor(mem_dc, COLOR_WHITE);

            let mut txt_rect = RECT {
                left: badge_cx + 22,
                top: 8,
                right: width - 20,
                bottom: 28,
            };
            let step_str: Vec<u16> = "Thinking...\0".encode_utf16().collect();
            DrawTextW(mem_dc, step_str.as_ptr(), -1, &mut txt_rect, DT_LEFT | DT_VCENTER | DT_SINGLELINE);
            DeleteObject(font_bold);

            // Progress bar
            let px1 = badge_cx + 22;
            let px2 = width - 24;
            let py = height / 2 + 10;
            let track_pen = CreatePen(PS_SOLID, 4, 0x0035191E);
            SelectObject(mem_dc, track_pen);
            MoveToEx(mem_dc, px1, py, null_mut());
            LineTo(mem_dc, px2, py);
            DeleteObject(track_pen);

            let fill_pen = CreatePen(PS_SOLID, 4, wave_color);
            SelectObject(mem_dc, fill_pen);
            MoveToEx(mem_dc, px1, py, null_mut());
            LineTo(mem_dc, px1 + (px2 - px1) / 2, py);
            DeleteObject(fill_pen);
        }
    }

    // Copy to physical screen
    BitBlt(hdc, 0, 0, width, height, mem_dc, 0, 0, SRCCOPY);

    // Cleanup GDI objects
    SelectObject(mem_dc, old_font);
    SelectObject(mem_dc, old_brush);
    SelectObject(mem_dc, old_pen);
    DeleteObject(badge_brush);
    DeleteObject(pill_brush);
    DeleteObject(border_pen);
    DeleteObject(font_bold);
    SelectObject(mem_dc, old_bmp);
    DeleteObject(mem_bmp);
    DeleteDC(mem_dc);
}

unsafe fn create_native_font(height: i32, bold: bool) -> windows_sys::Win32::Graphics::Gdi::HFONT {
    let weight = if bold { 700 } else { 400 };
    let font_name: Vec<u16> = "Segoe UI\0".encode_utf16().collect();
    CreateFontW(
        -height, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, font_name.as_ptr(),
    )
}

// ---------------------------------------------------------------------------
// Main Entry Point
// ---------------------------------------------------------------------------

fn main() {
    let saved_color = load_saved_color_index();

    *APP.lock().unwrap() = Some(AppState {
        state: State::Idle,
        color_idx: saved_color,
        width: IDLE_W,
        height: IDLE_H,
        wave_time: 0.0,
        smoothed_volume: 0.0,
        last_interaction: Instant::now(),
    });

    unsafe {
        let hinstance = GetModuleHandleW(null_mut());
        let class_name: Vec<u16> = "MakimaNativeDynamicIslandClass\0".encode_utf16().collect();

        let wnd_class = WNDCLASSEXW {
            cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
            style: CS_HREDRAW | CS_VREDRAW,
            lpfnWndProc: Some(wnd_proc),
            cbClsExtra: 0,
            cbWndExtra: 0,
            hInstance: hinstance,
            hIcon: null_mut(),
            hCursor: null_mut(),
            hbrBackground: null_mut(),
            lpszMenuName: null_mut(),
            lpszClassName: class_name.as_ptr(),
            hIconSm: null_mut(),
        };

        RegisterClassExW(&wnd_class);

        let screen_w = GetSystemMetrics(SM_CXSCREEN);
        let pos_x = (screen_w - IDLE_W) / 2;
        let pos_y = 12;

        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            class_name.as_ptr(),
            class_name.as_ptr(),
            WS_POPUP,
            pos_x,
            pos_y,
            IDLE_W,
            IDLE_H,
            null_mut(),
            null_mut(),
            hinstance,
            null_mut(),
        );

        GLOBAL_HWND.store(hwnd as u32, Ordering::SeqCst);

        // Hardware DWM Transparency: colorkey becomes 100% transparent directly to desktop
        SetLayeredWindowAttributes(hwnd, COLOR_KEY, 0, LWA_COLORKEY);

        // Register Global Hotkey Alt+Space
        RegisterHotKey(hwnd, 1, MOD_ALT, VK_SPACE as u32);

        // 30ms animation timer (33 FPS)
        SetTimer(hwnd, 1, 30, None);

        ShowWindow(hwnd, SW_SHOW);

        let mut msg: MSG = std::mem::zeroed();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            DispatchMessageW(&msg);
        }
    }
}
