#![windows_subsystem = "windows"]

use std::ffi::c_void;
use std::fs;
use std::io::{ErrorKind, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::ptr::{null, null_mut};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use data_encoding::BASE64;
use httparse::{Response, Status, EMPTY_HEADER};
use serde::{Deserialize, Serialize};
use sha1::{Digest, Sha1};
use windows_sys::core::{GUID, HRESULT};
use windows_sys::Win32::Foundation::{COLORREF, HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
use windows_sys::Win32::Graphics::Gdi::{
    BeginPaint, BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen,
    CreateSolidBrush, DeleteDC, DeleteObject, DrawTextW, Ellipse, EndPaint, FillRect,
    GetMonitorInfoW, InvalidateRect, LineTo, MonitorFromRect, MoveToEx, RoundRect, SelectObject,
    SetBkMode, SetTextColor, DT_CENTER, DT_END_ELLIPSIS, DT_LEFT, DT_SINGLELINE, DT_VCENTER, HDC,
    MONITORINFO, MONITOR_DEFAULTTONEAREST, PAINTSTRUCT, PS_SOLID, SRCCOPY, TRANSPARENT,
};
use windows_sys::Win32::Media::Audio::{
    eCapture, eConsole, MMDeviceEnumerator, AUDCLNT_BUFFERFLAGS_SILENT, AUDCLNT_SHAREMODE_SHARED,
    WAVEFORMATEX, WAVEFORMATEXTENSIBLE, WAVE_FORMAT_PCM,
};
use windows_sys::Win32::Media::KernelStreaming::{KSDATAFORMAT_SUBTYPE_PCM, WAVE_FORMAT_EXTENSIBLE};
use windows_sys::Win32::Media::Multimedia::{KSDATAFORMAT_SUBTYPE_IEEE_FLOAT, WAVE_FORMAT_IEEE_FLOAT};
use windows_sys::Win32::Security::Cryptography::{BCryptGenRandom, BCRYPT_USE_SYSTEM_PREFERRED_RNG};
use windows_sys::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_ALL,
    COINIT_MULTITHREADED,
};
use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
    DragDetect, RegisterHotKey, ReleaseCapture, MOD_ALT, VK_ESCAPE, VK_SPACE,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetCursorPos, GetMessageW, GetSystemMetrics,
    GetWindowRect, KillTimer, PostMessageW, PostQuitMessage, RegisterClassExW, SendMessageW,
    SetLayeredWindowAttributes, SetTimer, SetWindowPos, ShowWindow, CS_HREDRAW, CS_VREDRAW,
    LWA_COLORKEY, MSG, SC_MOVE, SM_CXSCREEN, SWP_NOACTIVATE, SWP_NOZORDER, SW_SHOW, WM_APP,
    WM_DESTROY, WM_HOTKEY, WM_KEYDOWN, WM_LBUTTONDOWN, WM_PAINT, WM_SYSCOMMAND, WM_TIMER,
    WNDCLASSEXW, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_POPUP,
};

// ---------------------------------------------------------------------------
// Constants & Colors (BGR format for Win32 COLORREF: 0x00BBGGRR)
// ---------------------------------------------------------------------------

const COLOR_KEY: COLORREF = 0x00010101; // DWM transparent key
const COLOR_BG_PILL: COLORREF = 0x00180B0D; // #0D0B18 in BGR
const COLOR_BORDER: COLORREF = 0x0044222A; // #2A2244 in BGR
const COLOR_BADGE: COLORREF = 0x00ED3A7C; // #7C3AED in BGR
const COLOR_TEXT: COLORREF = 0x00F9F5F1; // #F1F5F9 in BGR
const COLOR_MUTED: COLORREF = 0x00B8A394; // #94A3B8 in BGR
const COLOR_WHITE: COLORREF = 0x00FFFFFF;

const WM_APP_HUD_UPDATE: u32 = WM_APP + 1;

struct Swatch {
    _name: &'static str,
    color: COLORREF,
    hex: &'static str,
}

const SWATCHES: [Swatch; 7] = [
    Swatch { _name: "Violet", color: 0x00FA8BA7, hex: "#A78BFA" },
    Swatch { _name: "Cyan", color: 0x00F8BD38, hex: "#38BDF8" },
    Swatch { _name: "Emerald", color: 0x0099D334, hex: "#34D399" },
    Swatch { _name: "Amber", color: 0x0024BFFB, hex: "#FBBF24" },
    Swatch { _name: "Rose", color: 0x00B672F4, hex: "#F472B6" },
    Swatch { _name: "Crimson", color: 0x007171F8, hex: "#F87171" },
    Swatch { _name: "White", color: 0x00FFFFFF, hex: "#FFFFFF" },
];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
struct IslandSettings {
    #[serde(alias = "wave_color_hex")]
    wave_color: String,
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

fn match_swatch_index(content: &str) -> usize {
    if let Ok(settings) = serde_json::from_str::<IslandSettings>(content) {
        let trimmed = settings.wave_color.trim();
        for (idx, sw) in SWATCHES.iter().enumerate() {
            if sw.hex.eq_ignore_ascii_case(trimmed) {
                return idx;
            }
        }
    }
    0 // Default to Violet
}

fn load_saved_color_index() -> usize {
    let path = get_settings_path();
    if let Ok(content) = fs::read_to_string(&path) {
        return match_swatch_index(&content);
    }
    0
}

fn save_color_index(idx: usize) {
    let path = get_settings_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let hex = SWATCHES[idx % SWATCHES.len()].hex.to_string();
    let settings = IslandSettings { wave_color: hex };
    if let Ok(json) = serde_json::to_string_pretty(&settings) {
        let _ = fs::write(&path, json);
    }
}

// ---------------------------------------------------------------------------
// Global Island State
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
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
    applied_size: (i32, i32),
    wave_time: f32,
    smoothed_volume: f32,
    mic_volume: f32,
    ws_voice_level: f32,
    last_ws_voice: Option<Instant>,
    step_label: String,
    progress_pct: f32,
    last_interaction: Instant,
}

static APP: Mutex<Option<AppState>> = Mutex::new(None);
static GLOBAL_HWND: AtomicUsize = AtomicUsize::new(0);
static SHUTDOWN: AtomicBool = AtomicBool::new(false);

const IDLE_W: i32 = 330;
const IDLE_H: i32 = 52;
const EXPANDED_W: i32 = 480;
const EXPANDED_H: i32 = 76;
const THINKING_W: i32 = 380;
const THINKING_H: i32 = 64;

fn post_hud_update() {
    let raw = GLOBAL_HWND.load(Ordering::SeqCst);
    if raw != 0 {
        unsafe {
            let _ = PostMessageW(raw as HWND, WM_APP_HUD_UPDATE, 0, 0);
        }
    }
}

// ---------------------------------------------------------------------------
// Pure /ws/hud Resolution & Event Parsing Helpers
// ---------------------------------------------------------------------------

fn resolve_hud_port_from(api_port: Option<&str>, fallback_port: Option<&str>) -> u16 {
    const DEFAULT_PORT: u16 = 8080;
    if let Some(raw) = api_port.map(str::trim).filter(|s| !s.is_empty()) {
        return raw
            .parse::<u16>()
            .ok()
            .filter(|&p| p >= 1)
            .unwrap_or(DEFAULT_PORT);
    }
    if let Some(raw) = fallback_port.map(str::trim).filter(|s| !s.is_empty()) {
        return raw
            .parse::<u16>()
            .ok()
            .filter(|&p| p >= 1)
            .unwrap_or(DEFAULT_PORT);
    }
    DEFAULT_PORT
}

fn resolve_hud_ws_url_from(api_port: Option<&str>, fallback_port: Option<&str>) -> String {
    let port = resolve_hud_port_from(api_port, fallback_port);
    format!("ws://127.0.0.1:{}/ws/hud", port)
}

fn resolve_hud_ws_url() -> String {
    let api_port = std::env::var("MAKIMA_API_PORT").ok();
    let fallback_port = std::env::var("MAKIMA_PORT").ok();
    resolve_hud_ws_url_from(api_port.as_deref(), fallback_port.as_deref())
}

fn normalize_progress(val: Option<f64>, default: f32) -> f32 {
    match val {
        Some(v) if v.is_finite() => {
            let scaled = if v > 1.0 && v <= 100.0 { v / 100.0 } else { v };
            (scaled as f32).clamp(0.0, 1.0)
        }
        _ => default,
    }
}

fn normalize_level(val: Option<f64>, default: f32) -> f32 {
    match val {
        Some(v) if v.is_finite() => (v as f32).clamp(0.0, 1.0),
        _ => default,
    }
}

fn normalize_step_label(label: Option<&str>, tool: Option<&str>, default: &str) -> String {
    let raw = if let Some(lbl) = label.map(str::trim).filter(|s| !s.is_empty()) {
        lbl.to_string()
    } else if let Some(tl) = tool.map(str::trim).filter(|s| !s.is_empty()) {
        format!("Running {}...", tl)
    } else {
        default.to_string()
    };

    let collapsed = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    let final_text = if collapsed.is_empty() {
        default.to_string()
    } else {
        collapsed
    };

    if final_text.chars().count() > 42 {
        let prefix: String = final_text.chars().take(39).collect();
        format!("{}...", prefix.trim_end())
    } else {
        final_text
    }
}

#[derive(Debug, PartialEq)]
enum HudEvent {
    Thinking { label: String, progress: f32 },
    RunEnd,
    VoiceLevel { level: f32 },
}

fn parse_hud_event(text: &str) -> Option<HudEvent> {
    let val: serde_json::Value = serde_json::from_str(text).ok()?;
    let obj = val.as_object()?;
    let m_type = obj.get("type")?.as_str()?;

    match m_type {
        "thinking_start" => {
            let label = normalize_step_label(
                obj.get("label").and_then(|v| v.as_str()),
                obj.get("tool").and_then(|v| v.as_str()),
                "Thinking...",
            );
            let progress = normalize_progress(obj.get("progress").and_then(|v| v.as_f64()), 0.15);
            Some(HudEvent::Thinking { label, progress })
        }
        "tool_progress" | "tool_start" => {
            let default_lbl = if m_type == "tool_start" {
                "Executing tool..."
            } else {
                "Processing..."
            };
            let default_pct = if m_type == "tool_start" { 0.2 } else { 0.5 };
            let label = normalize_step_label(
                obj.get("label").and_then(|v| v.as_str()),
                obj.get("tool").and_then(|v| v.as_str()),
                default_lbl,
            );
            let progress =
                normalize_progress(obj.get("progress").and_then(|v| v.as_f64()), default_pct);
            Some(HudEvent::Thinking { label, progress })
        }
        "run_end" | "tool_end" | "assistant_message" => Some(HudEvent::RunEnd),
        "voice_level" => {
            let level = normalize_level(obj.get("level").and_then(|v| v.as_f64()), 0.0);
            Some(HudEvent::VoiceLevel { level })
        }
        "audio_chunk" | "tts_speaking" => Some(HudEvent::VoiceLevel { level: 0.5 }),
        _ => None,
    }
}

// ---------------------------------------------------------------------------
// Multi-Monitor Position-Preserving Resize
// ---------------------------------------------------------------------------

unsafe fn resize_preserve_position(hwnd: HWND, new_w: i32, new_h: i32) {
    let mut rect: RECT = std::mem::zeroed();
    let (mut new_x, mut new_y) = if GetWindowRect(hwnd, &mut rect) != 0 {
        let old_w = rect.right - rect.left;
        (rect.left + old_w / 2 - new_w / 2, rect.top)
    } else {
        let screen_w = GetSystemMetrics(SM_CXSCREEN);
        rect = RECT {
            left: (screen_w - new_w) / 2,
            top: 12,
            right: (screen_w + new_w) / 2,
            bottom: 12 + new_h,
        };
        (rect.left, rect.top)
    };

    let hmon = MonitorFromRect(&rect, MONITOR_DEFAULTTONEAREST);
    if !hmon.is_null() {
        let mut mi: MONITORINFO = std::mem::zeroed();
        mi.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
        if GetMonitorInfoW(hmon, &mut mi) != 0 {
            let max_x = (mi.rcWork.right - new_w).max(mi.rcWork.left);
            let max_y = (mi.rcWork.bottom - new_h).max(mi.rcWork.top);
            new_x = new_x.clamp(mi.rcWork.left, max_x);
            new_y = new_y.clamp(mi.rcWork.top, max_y);
        }
    }

    SetWindowPos(
        hwnd,
        null_mut(),
        new_x,
        new_y,
        new_w,
        new_h,
        SWP_NOZORDER | SWP_NOACTIVATE,
    );
}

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

            let (state, color_idx, w, h, wave_time, vol, step_label, progress_pct) = {
                let lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                if let Some(ref s) = *lock {
                    (
                        s.state,
                        s.color_idx,
                        s.width,
                        s.height,
                        s.wave_time,
                        s.smoothed_volume,
                        s.step_label.clone(),
                        s.progress_pct,
                    )
                } else {
                    (
                        State::Idle,
                        0,
                        IDLE_W,
                        IDLE_H,
                        0.0,
                        0.0,
                        "Thinking...".to_string(),
                        0.0,
                    )
                }
            };

            paint_island(
                hdc,
                state,
                color_idx,
                w,
                h,
                wave_time,
                vol,
                &step_label,
                progress_pct,
            );
            EndPaint(hwnd, &mut ps);
            0
        }

        WM_LBUTTONDOWN => {
            let x = (lparam & 0xFFFF) as i16 as i32;
            let y = ((lparam >> 16) & 0xFFFF) as i16 as i32;

            {
                let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                if let Some(ref mut app) = *lock {
                    if app.state == State::Listening {
                        let swatch_start_x = app.width - (SWATCHES.len() as i32 * 17) - 16;
                        let cy = app.height / 2;
                        for (i, _) in SWATCHES.iter().enumerate() {
                            let sx = swatch_start_x + (i as i32 * 17);
                            let dx = x - sx;
                            let dy = y - cy;
                            if dx * dx + dy * dy <= 49 {
                                app.color_idx = i;
                                save_color_index(i);
                                app.last_interaction = Instant::now();
                                InvalidateRect(hwnd, null_mut(), 0);
                                return 0;
                            }
                        }
                    }
                }
            }

            let mut pt = POINT { x: 0, y: 0 };
            GetCursorPos(&mut pt);
            if DragDetect(hwnd, pt) != 0 {
                ReleaseCapture();
                SendMessageW(hwnd, WM_SYSCOMMAND, (SC_MOVE | 2) as usize, 0);
                return 0;
            }

            let resize_target: Option<(i32, i32)> = {
                let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                if let Some(ref mut app) = *lock {
                    match app.state {
                        State::Idle => {
                            app.state = State::Listening;
                            app.width = EXPANDED_W;
                            app.height = EXPANDED_H;
                            app.applied_size = (EXPANDED_W, EXPANDED_H);
                            app.last_interaction = Instant::now();
                            Some((EXPANDED_W, EXPANDED_H))
                        }
                        State::Listening => {
                            app.state = State::Idle;
                            app.width = IDLE_W;
                            app.height = IDLE_H;
                            app.mic_volume = 0.0;
                            app.smoothed_volume = 0.0;
                            app.applied_size = (IDLE_W, IDLE_H);
                            Some((IDLE_W, IDLE_H))
                        }
                        State::Thinking => None,
                    }
                } else {
                    None
                }
            };

            if let Some((new_w, new_h)) = resize_target {
                resize_preserve_position(hwnd, new_w, new_h);
                InvalidateRect(hwnd, null_mut(), 0);
            }
            0
        }

        WM_KEYDOWN => {
            if wparam == VK_ESCAPE as usize {
                let mut changed = false;
                {
                    let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                    if let Some(ref mut app) = *lock {
                        if app.state != State::Idle || app.applied_size != (IDLE_W, IDLE_H) {
                            app.state = State::Idle;
                            app.width = IDLE_W;
                            app.height = IDLE_H;
                            app.mic_volume = 0.0;
                            app.smoothed_volume = 0.0;
                            app.applied_size = (IDLE_W, IDLE_H);
                            changed = true;
                        }
                    }
                }
                if changed {
                    resize_preserve_position(hwnd, IDLE_W, IDLE_H);
                    InvalidateRect(hwnd, null_mut(), 0);
                }
            } else if wparam == VK_SPACE as usize {
                let resize_target: Option<(i32, i32)> = {
                    let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                    app_toggle_idle_listening(lock.as_mut())
                };
                if let Some((new_w, new_h)) = resize_target {
                    resize_preserve_position(hwnd, new_w, new_h);
                    InvalidateRect(hwnd, null_mut(), 0);
                }
            }
            0
        }

        WM_HOTKEY => {
            let resize_target: Option<(i32, i32)> = {
                let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                app_toggle_idle_listening(lock.as_mut())
            };
            if let Some((new_w, new_h)) = resize_target {
                resize_preserve_position(hwnd, new_w, new_h);
                InvalidateRect(hwnd, null_mut(), 0);
            }
            0
        }

        WM_APP_HUD_UPDATE => {
            let resize_target: Option<(i32, i32)> = {
                let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                if let Some(ref mut app) = *lock {
                    if app.applied_size != (app.width, app.height) {
                        app.applied_size = (app.width, app.height);
                        Some((app.width, app.height))
                    } else {
                        None
                    }
                } else {
                    None
                }
            };
            if let Some((new_w, new_h)) = resize_target {
                resize_preserve_position(hwnd, new_w, new_h);
            }
            InvalidateRect(hwnd, null_mut(), 0);
            0
        }

        WM_TIMER => {
            let mut should_collapse = false;
            let mut should_repaint = false;
            {
                let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
                if let Some(ref mut app) = *lock {
                    let ws_active = app
                        .last_ws_voice
                        .map(|t| t.elapsed() < Duration::from_millis(450))
                        .unwrap_or(false);
                    if !ws_active {
                        app.ws_voice_level = 0.0;
                    }

                    if app.state == State::Listening {
                        let target_vol = app.mic_volume.max(app.ws_voice_level).clamp(0.0, 1.0);
                        if !app.smoothed_volume.is_finite() {
                            app.smoothed_volume = 0.0;
                        }
                        if target_vol > app.smoothed_volume {
                            app.smoothed_volume += (target_vol - app.smoothed_volume) * 0.6;
                        } else {
                            app.smoothed_volume += (target_vol - app.smoothed_volume) * 0.15;
                        }

                        if target_vol > 0.02 {
                            app.last_interaction = Instant::now();
                        }
                        app.wave_time += 0.25;

                        // Auto-silence timeout: after 10s of silence, collapse to idle
                        if app.last_interaction.elapsed() > Duration::from_secs(10) {
                            app.state = State::Idle;
                            app.width = IDLE_W;
                            app.height = IDLE_H;
                            app.mic_volume = 0.0;
                            app.smoothed_volume = 0.0;
                            app.applied_size = (IDLE_W, IDLE_H);
                            should_collapse = true;
                        }
                        should_repaint = true;
                    }
                }
            }

            if should_collapse {
                resize_preserve_position(hwnd, IDLE_W, IDLE_H);
            }
            if should_repaint || should_collapse {
                InvalidateRect(hwnd, null_mut(), 0);
            }
            0
        }

        WM_DESTROY => {
            SHUTDOWN.store(true, Ordering::SeqCst);
            GLOBAL_HWND.store(0, Ordering::SeqCst);
            KillTimer(hwnd, 1);
            PostQuitMessage(0);
            0
        }

        _ => DefWindowProcW(hwnd, msg, wparam, lparam),
    }
}

fn app_toggle_idle_listening(app_opt: Option<&mut AppState>) -> Option<(i32, i32)> {
    let app = app_opt?;
    if app.state == State::Idle {
        app.state = State::Listening;
        app.width = EXPANDED_W;
        app.height = EXPANDED_H;
        app.applied_size = (EXPANDED_W, EXPANDED_H);
        app.last_interaction = Instant::now();
        Some((EXPANDED_W, EXPANDED_H))
    } else {
        app.state = State::Idle;
        app.width = IDLE_W;
        app.height = IDLE_H;
        app.mic_volume = 0.0;
        app.smoothed_volume = 0.0;
        app.applied_size = (IDLE_W, IDLE_H);
        Some((IDLE_W, IDLE_H))
    }
}

// ---------------------------------------------------------------------------
// Double-Buffered Native GDI Drawing
// ---------------------------------------------------------------------------

#[allow(clippy::too_many_arguments)]
unsafe fn paint_island(
    hdc: HDC,
    state: State,
    color_idx: usize,
    width: i32,
    height: i32,
    wave_time: f32,
    vol: f32,
    step_label: &str,
    progress_pct: f32,
) {
    let mem_dc = CreateCompatibleDC(hdc);
    let mem_bmp = CreateCompatibleBitmap(hdc, width, height);
    let old_bmp = SelectObject(mem_dc, mem_bmp);

    // 1. Fill entire canvas with COLOR_KEY (DWM transparent key)
    let key_brush = CreateSolidBrush(COLOR_KEY);
    let rect = RECT {
        left: 0,
        top: 0,
        right: width,
        bottom: height,
    };
    FillRect(mem_dc, &rect, key_brush);
    DeleteObject(key_brush);

    // 2. Draw Rounded Obsidian Pill
    let pill_brush = CreateSolidBrush(COLOR_BG_PILL);
    let border_pen = CreatePen(PS_SOLID, 1, COLOR_BORDER);
    let old_brush = SelectObject(mem_dc, pill_brush);
    let old_pen = SelectObject(mem_dc, border_pen);

    let corner_r = if height <= 54 { 46 } else { 56 };
    RoundRect(mem_dc, 2, 2, width - 2, height - 2, corner_r, corner_r);

    // 3. Draw Violet "N" Badge
    let badge_brush = CreateSolidBrush(COLOR_BADGE);
    SelectObject(mem_dc, badge_brush);
    let badge_cy = height / 2;
    let badge_cx = 26;
    let br = 13;
    Ellipse(
        mem_dc,
        badge_cx - br,
        badge_cy - br,
        badge_cx + br,
        badge_cy + br,
    );

    // N Badge Text
    SetBkMode(mem_dc, TRANSPARENT as i32);
    SetTextColor(mem_dc, COLOR_WHITE);
    let font_badge = create_native_font(15, true);
    let old_font = SelectObject(mem_dc, font_badge);

    let mut badge_rect = RECT {
        left: badge_cx - br,
        top: badge_cy - br - 1,
        right: badge_cx + br,
        bottom: badge_cy + br,
    };
    let n_str: Vec<u16> = "N\0".encode_utf16().collect();
    DrawTextW(
        mem_dc,
        n_str.as_ptr(),
        1,
        &mut badge_rect,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE,
    );

    let wave_color = SWATCHES[color_idx % SWATCHES.len()].color;

    // 4. Draw State Contents (always restoring previous GDI selection before DeleteObject)
    match state {
        State::Idle => {
            let font_reg = create_native_font(14, false);
            let prev_font = SelectObject(mem_dc, font_reg);
            SetTextColor(mem_dc, COLOR_MUTED);

            let mut txt_rect = RECT {
                left: badge_cx + 22,
                top: 0,
                right: width - 35,
                bottom: height,
            };
            let prompt_str: Vec<u16> = "Ask NEURIX AI anything...\0".encode_utf16().collect();
            DrawTextW(
                mem_dc,
                prompt_str.as_ptr(),
                -1,
                &mut txt_rect,
                DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
            );
            SelectObject(mem_dc, prev_font);
            DeleteObject(font_reg);

            // Right breathing dot in current wave color
            let dot_brush = CreateSolidBrush(wave_color);
            let prev_brush = SelectObject(mem_dc, dot_brush);
            let dcx = width - 24;
            let dcy = badge_cy;
            Ellipse(mem_dc, dcx - 4, dcy - 4, dcx + 4, dcy + 4);
            SelectObject(mem_dc, prev_brush);
            DeleteObject(dot_brush);
        }

        State::Listening => {
            let num_bars = 15;
            let bar_w = 4;
            let bar_gap = 5;
            let start_x = badge_cx + 24;
            let wave_cy = height / 2;

            let wave_pen = CreatePen(PS_SOLID, bar_w, wave_color);
            let prev_pen = SelectObject(mem_dc, wave_pen);

            for i in 0..num_bars {
                let bx = start_x + (i as i32 * (bar_w + bar_gap));
                let dist = (i as f32 - (num_bars as f32 / 2.0)).abs();
                let bell = (-dist * dist / 14.0).exp();

                let h_val = if vol > 0.02 {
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
            SelectObject(mem_dc, prev_pen);
            DeleteObject(wave_pen);

            // Color Swatches on Right
            let swatch_start_x = width - (SWATCHES.len() as i32 * 17) - 16;
            for (i, sw) in SWATCHES.iter().enumerate() {
                let sx = swatch_start_x + (i as i32 * 17);
                let sy = wave_cy;
                let is_active = i == color_idx;

                if is_active {
                    let halo_pen = CreatePen(PS_SOLID, 1, COLOR_WHITE);
                    let prev_halo = SelectObject(mem_dc, halo_pen);
                    Ellipse(mem_dc, sx - 7, sy - 7, sx + 7, sy + 7);
                    SelectObject(mem_dc, prev_halo);
                    DeleteObject(halo_pen);
                }

                let sw_brush = CreateSolidBrush(sw.color);
                let prev_sw = SelectObject(mem_dc, sw_brush);
                let r = if is_active { 5 } else { 4 };
                Ellipse(mem_dc, sx - r, sy - r, sx + r, sy + r);
                SelectObject(mem_dc, prev_sw);
                DeleteObject(sw_brush);
            }
        }

        State::Thinking => {
            let font_thinking = create_native_font(13, true);
            let prev_font = SelectObject(mem_dc, font_thinking);
            SetTextColor(mem_dc, COLOR_TEXT);

            let mut txt_rect = RECT {
                left: badge_cx + 22,
                top: 8,
                right: width - 20,
                bottom: 28,
            };
            let display_label = normalize_step_label(Some(step_label), None, "Thinking...");
            let mut step_str: Vec<u16> = display_label.encode_utf16().collect();
            step_str.push(0);
            DrawTextW(
                mem_dc,
                step_str.as_ptr(),
                -1,
                &mut txt_rect,
                DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
            );
            SelectObject(mem_dc, prev_font);
            DeleteObject(font_thinking);

            // Progress bar
            let px1 = badge_cx + 22;
            let px2 = width - 24;
            let py = height / 2 + 10;
            let track_pen = CreatePen(PS_SOLID, 4, 0x0035191E);
            let prev_track = SelectObject(mem_dc, track_pen);
            MoveToEx(mem_dc, px1, py, null_mut());
            LineTo(mem_dc, px2, py);
            SelectObject(mem_dc, prev_track);
            DeleteObject(track_pen);

            let clamped = if progress_pct.is_finite() {
                progress_pct.clamp(0.05, 1.0)
            } else {
                0.5
            };
            let fill_x = (px1 + ((px2 - px1) as f32 * clamped) as i32)
                .max(px1 + 8)
                .min(px2);
            let fill_pen = CreatePen(PS_SOLID, 4, wave_color);
            let prev_fill = SelectObject(mem_dc, fill_pen);
            MoveToEx(mem_dc, px1, py, null_mut());
            LineTo(mem_dc, fill_x, py);
            SelectObject(mem_dc, prev_fill);
            DeleteObject(fill_pen);
        }
    }

    // Copy to physical screen
    BitBlt(hdc, 0, 0, width, height, mem_dc, 0, 0, SRCCOPY);

    // Cleanup GDI objects in reverse selection order
    SelectObject(mem_dc, old_font);
    SelectObject(mem_dc, old_brush);
    SelectObject(mem_dc, old_pen);
    DeleteObject(badge_brush);
    DeleteObject(pill_brush);
    DeleteObject(border_pen);
    DeleteObject(font_badge);
    SelectObject(mem_dc, old_bmp);
    DeleteObject(mem_bmp);
    DeleteDC(mem_dc);
}

unsafe fn create_native_font(height: i32, bold: bool) -> windows_sys::Win32::Graphics::Gdi::HFONT {
    let weight = if bold { 700 } else { 400 };
    let font_name: Vec<u16> = "Segoe UI\0".encode_utf16().collect();
    CreateFontW(
        -height,
        0,
        0,
        0,
        weight,
        0,
        0,
        0,
        1,
        0,
        0,
        4,
        0,
        font_name.as_ptr(),
    )
}

// ---------------------------------------------------------------------------
// Background /ws/hud Client Thread (Pure-Rust RFC 6455 over TcpStream)
// ---------------------------------------------------------------------------

const WS_GUID: &[u8] = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const WS_MAX_FRAME_LEN: usize = 4 * 1024 * 1024;

fn sleep_interruptible(duration: Duration) {
    let mut remaining = duration;
    let step = Duration::from_millis(200);
    while !SHUTDOWN.load(Ordering::Relaxed) && !remaining.is_zero() {
        let chunk = remaining.min(step);
        std::thread::sleep(chunk);
        remaining = remaining.saturating_sub(chunk);
    }
}

fn fill_random_bytes(buf: &mut [u8]) -> Result<(), ()> {
    if buf.is_empty() {
        return Ok(());
    }
    let status = unsafe {
        BCryptGenRandom(
            null_mut(),
            buf.as_mut_ptr(),
            buf.len() as u32,
            BCRYPT_USE_SYSTEM_PREFERRED_RNG,
        )
    };
    if status >= 0 {
        Ok(())
    } else {
        Err(())
    }
}

fn compute_ws_accept_key(sec_key: &str) -> String {
    let mut hasher = Sha1::new();
    hasher.update(sec_key.as_bytes());
    hasher.update(WS_GUID);
    BASE64.encode(&hasher.finalize())
}

#[derive(Debug, PartialEq, Eq)]
struct ParsedWsUrl {
    host: String,
    port: u16,
    path: String,
    host_header: String,
}

fn parse_ws_url(url: &str) -> Option<ParsedWsUrl> {
    let rest = url.strip_prefix("ws://")?;
    let (authority, path) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, "/"),
    };
    if authority.is_empty() {
        return None;
    }

    let (host, port) = if let Some(after_bracket) = authority.strip_prefix('[') {
        let close_idx = after_bracket.find(']')?;
        let h = &after_bracket[..close_idx];
        let tail = &after_bracket[close_idx + 1..];
        let p = if let Some(port_str) = tail.strip_prefix(':') {
            port_str.parse::<u16>().ok().filter(|&p| p >= 1)?
        } else if tail.is_empty() {
            80
        } else {
            return None;
        };
        (h.to_string(), p)
    } else if let Some(colon_idx) = authority.rfind(':') {
        let h = &authority[..colon_idx];
        let port_str = &authority[colon_idx + 1..];
        let p = port_str.parse::<u16>().ok().filter(|&p| p >= 1)?;
        (h.to_string(), p)
    } else {
        (authority.to_string(), 80)
    };

    if host.is_empty() {
        return None;
    }
    Some(ParsedWsUrl {
        host,
        port,
        path: path.to_string(),
        host_header: authority.to_string(),
    })
}

#[derive(Debug, PartialEq, Eq)]
struct WsFrame {
    fin: bool,
    opcode: u8,
    payload: Vec<u8>,
}

fn encode_ws_frame(fin: bool, opcode: u8, payload: &[u8], mask_key: [u8; 4]) -> Vec<u8> {
    let len = payload.len();
    let mut out = Vec::with_capacity(14 + len);
    let b0 = if fin { 0x80 } else { 0x00 } | (opcode & 0x0F);
    out.push(b0);

    if len < 126 {
        out.push(0x80 | (len as u8));
    } else if len <= u16::MAX as usize {
        out.push(0x80 | 126);
        out.extend_from_slice(&(len as u16).to_be_bytes());
    } else {
        out.push(0x80 | 127);
        out.extend_from_slice(&(len as u64).to_be_bytes());
    }

    out.extend_from_slice(&mask_key);
    for (i, &b) in payload.iter().enumerate() {
        out.push(b ^ mask_key[i % 4]);
    }
    out
}

fn try_decode_ws_frame(buf: &mut Vec<u8>) -> Result<Option<WsFrame>, &'static str> {
    if buf.len() < 2 {
        return Ok(None);
    }
    let b0 = buf[0];
    let b1 = buf[1];
    if (b0 & 0x70) != 0 {
        return Err("unsupported rsv bits");
    }
    let fin = (b0 & 0x80) != 0;
    let opcode = b0 & 0x0F;
    let masked = (b1 & 0x80) != 0;
    let len7 = b1 & 0x7F;

    let mut offset = 2usize;
    let payload_len: usize = if len7 < 126 {
        len7 as usize
    } else if len7 == 126 {
        if buf.len() < offset + 2 {
            return Ok(None);
        }
        let n = u16::from_be_bytes([buf[offset], buf[offset + 1]]) as usize;
        offset += 2;
        n
    } else {
        if buf.len() < offset + 8 {
            return Ok(None);
        }
        let n = u64::from_be_bytes([
            buf[offset],
            buf[offset + 1],
            buf[offset + 2],
            buf[offset + 3],
            buf[offset + 4],
            buf[offset + 5],
            buf[offset + 6],
            buf[offset + 7],
        ]);
        offset += 8;
        if (n >> 63) != 0 || n > WS_MAX_FRAME_LEN as u64 {
            return Err("frame payload too large");
        }
        n as usize
    };

    if payload_len > WS_MAX_FRAME_LEN {
        return Err("frame payload exceeds limit");
    }

    let mask_key = if masked {
        if buf.len() < offset + 4 {
            return Ok(None);
        }
        let k = [
            buf[offset],
            buf[offset + 1],
            buf[offset + 2],
            buf[offset + 3],
        ];
        offset += 4;
        Some(k)
    } else {
        None
    };

    let total_len = offset.saturating_add(payload_len);
    if buf.len() < total_len {
        return Ok(None);
    }

    let mut payload = buf[offset..total_len].to_vec();
    if let Some(k) = mask_key {
        for (i, b) in payload.iter_mut().enumerate() {
            *b ^= k[i % 4];
        }
    }
    buf.drain(..total_len);
    Ok(Some(WsFrame {
        fin,
        opcode,
        payload,
    }))
}

fn find_header_end(buf: &[u8]) -> Option<usize> {
    buf.windows(4).position(|w| w == b"\r\n\r\n").map(|i| i + 4)
}

fn validate_handshake_response(raw: &[u8], expected_accept: &str) -> Result<usize, &'static str> {
    let mut headers = [EMPTY_HEADER; 32];
    let mut resp = Response::new(&mut headers);
    let hdr_len = match resp.parse(raw) {
        Ok(Status::Complete(n)) => n,
        Ok(Status::Partial) => return Err("incomplete http response"),
        Err(_) => return Err("malformed http response"),
    };

    if resp.code != Some(101) {
        return Err("non-101 status");
    }

    let mut has_upgrade = false;
    let mut has_connection_upgrade = false;
    let mut accept_ok = false;

    for hdr in resp.headers.iter() {
        let name = hdr.name.trim();
        let Ok(val) = std::str::from_utf8(hdr.value) else {
            continue;
        };
        if name.eq_ignore_ascii_case("upgrade") && val.trim().eq_ignore_ascii_case("websocket") {
            has_upgrade = true;
        } else if name.eq_ignore_ascii_case("connection")
            && val
                .split(',')
                .any(|part| part.trim().eq_ignore_ascii_case("upgrade"))
        {
            has_connection_upgrade = true;
        } else if name.eq_ignore_ascii_case("sec-websocket-accept")
            && val.trim() == expected_accept
        {
            accept_ok = true;
        }
    }

    if has_upgrade && has_connection_upgrade && accept_ok {
        Ok(hdr_len)
    } else {
        Err("invalid websocket upgrade headers")
    }
}

enum WsRead {
    Text(String),
    Closed,
}

struct WsClient {
    stream: TcpStream,
    read_buf: Vec<u8>,
    frag_opcode: Option<u8>,
    frag_buf: Vec<u8>,
}

impl WsClient {
    fn connect(url: &str, auth_token: Option<&str>) -> Result<Self, ()> {
        let parsed = parse_ws_url(url).ok_or(())?;
        let mut addrs = (parsed.host.as_str(), parsed.port)
            .to_socket_addrs()
            .map_err(|_| ())?;
        let sock_addr = addrs.next().ok_or(())?;
        let mut stream = TcpStream::connect_timeout(&sock_addr, Duration::from_secs(3)).map_err(|_| ())?;
        let _ = stream.set_read_timeout(Some(Duration::from_millis(400)));
        let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));

        let mut key_bytes = [0u8; 16];
        fill_random_bytes(&mut key_bytes)?;
        let sec_key = BASE64.encode(&key_bytes);
        let expected_accept = compute_ws_accept_key(&sec_key);

        let mut req = format!(
            "GET {} HTTP/1.1\r\nHost: {}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {}\r\nSec-WebSocket-Version: 13\r\n",
            parsed.path, parsed.host_header, sec_key
        );
        if let Some(tok) = auth_token {
            let clean: String = tok
                .trim()
                .chars()
                .filter(|&c| c != '\r' && c != '\n')
                .collect();
            if !clean.is_empty() {
                req.push_str(&format!("x-makima-token: {}\r\n", clean));
            }
        }
        req.push_str("\r\n");

        stream.write_all(req.as_bytes()).map_err(|_| ())?;

        let mut resp_buf = Vec::with_capacity(1024);
        let mut tmp = [0u8; 2048];
        let handshake_start = Instant::now();
        let hdr_end = loop {
            if SHUTDOWN.load(Ordering::Relaxed) {
                return Err(());
            }
            if handshake_start.elapsed() > Duration::from_secs(5) {
                return Err(());
            }
            match stream.read(&mut tmp) {
                Ok(0) => return Err(()),
                Ok(n) => {
                    resp_buf.extend_from_slice(&tmp[..n]);
                    if resp_buf.len() > 16 * 1024 {
                        return Err(());
                    }
                    if let Some(end) = find_header_end(&resp_buf) {
                        break end;
                    }
                }
                Err(ref e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {
                    continue;
                }
                Err(_) => return Err(()),
            }
        };

        let consumed = validate_handshake_response(&resp_buf[..hdr_end], &expected_accept)
            .map_err(|_| ())?;
        let remaining = resp_buf[consumed..].to_vec();

        Ok(Self {
            stream,
            read_buf: remaining,
            frag_opcode: None,
            frag_buf: Vec::new(),
        })
    }

    fn send_control(&mut self, opcode: u8, payload: &[u8]) -> Result<(), ()> {
        let mut mask = [0u8; 4];
        fill_random_bytes(&mut mask)?;
        let bounded = &payload[..payload.len().min(125)];
        let frame = encode_ws_frame(true, opcode, bounded, mask);
        self.stream.write_all(&frame).map_err(|_| ())
    }

    fn read_message(&mut self) -> Result<WsRead, ()> {
        let mut tmp = [0u8; 4096];
        loop {
            if SHUTDOWN.load(Ordering::Relaxed) {
                return Ok(WsRead::Closed);
            }
            if let Some(frame) = try_decode_ws_frame(&mut self.read_buf).map_err(|_| ())? {
                match frame.opcode {
                    0x8 => {
                        if !frame.fin || frame.payload.len() > 125 {
                            return Err(());
                        }
                        let _ = self.send_control(0x8, &[]);
                        return Ok(WsRead::Closed);
                    }
                    0x9 => {
                        if !frame.fin || frame.payload.len() > 125 {
                            return Err(());
                        }
                        self.send_control(0xA, &frame.payload)?;
                    }
                    0xA => {
                        if !frame.fin || frame.payload.len() > 125 {
                            return Err(());
                        }
                    }
                    0x1 | 0x2 => {
                        if self.frag_opcode.is_some() {
                            return Err(());
                        }
                        if frame.fin {
                            if frame.opcode == 0x1 {
                                let txt = String::from_utf8(frame.payload).map_err(|_| ())?;
                                return Ok(WsRead::Text(txt));
                            }
                        } else {
                            self.frag_opcode = Some(frame.opcode);
                            self.frag_buf = frame.payload;
                        }
                    }
                    0x0 => {
                        let Some(op) = self.frag_opcode else {
                            return Err(());
                        };
                        if self.frag_buf.len().saturating_add(frame.payload.len()) > WS_MAX_FRAME_LEN {
                            return Err(());
                        }
                        self.frag_buf.extend_from_slice(&frame.payload);
                        if frame.fin {
                            self.frag_opcode = None;
                            let assembled = std::mem::take(&mut self.frag_buf);
                            if op == 0x1 {
                                let txt = String::from_utf8(assembled).map_err(|_| ())?;
                                return Ok(WsRead::Text(txt));
                            }
                        }
                    }
                    _ => return Err(()),
                }
                continue;
            }

            match self.stream.read(&mut tmp) {
                Ok(0) => return Ok(WsRead::Closed),
                Ok(n) => self.read_buf.extend_from_slice(&tmp[..n]),
                Err(ref e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {
                    continue;
                }
                Err(_) => return Err(()),
            }
        }
    }
}

fn apply_hud_event(ev: HudEvent) {
    let mut need_ui_update = false;
    {
        let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(ref mut app) = *lock {
            match ev {
                HudEvent::Thinking { label, progress } => {
                    app.state = State::Thinking;
                    app.width = THINKING_W;
                    app.height = THINKING_H;
                    app.step_label = label;
                    app.progress_pct = progress;
                    app.mic_volume = 0.0;
                    need_ui_update = true;
                }
                HudEvent::RunEnd => {
                    if app.state == State::Thinking {
                        app.state = State::Idle;
                        app.width = IDLE_W;
                        app.height = IDLE_H;
                        need_ui_update = true;
                    }
                }
                HudEvent::VoiceLevel { level } => {
                    app.ws_voice_level = level;
                    app.last_ws_voice = Some(Instant::now());
                    if app.state == State::Listening && level > 0.02 {
                        app.last_interaction = Instant::now();
                    }
                }
            }
        }
    }
    if need_ui_update {
        post_hud_update();
    }
}

fn start_ws_hud_thread() {
    std::thread::spawn(|| {
        let mut backoff = Duration::from_secs(1);
        let max_backoff = Duration::from_secs(10);

        while !SHUTDOWN.load(Ordering::Relaxed) {
            let url = resolve_hud_ws_url();
            let token = std::env::var("MAKIMA_AUTH_TOKEN").ok();

            match WsClient::connect(&url, token.as_deref()) {
                Ok(mut client) => {
                    backoff = Duration::from_secs(1);
                    while !SHUTDOWN.load(Ordering::Relaxed) {
                        match client.read_message() {
                            Ok(WsRead::Text(txt)) => {
                                if let Some(ev) = parse_hud_event(&txt) {
                                    apply_hud_event(ev);
                                }
                            }
                            Ok(WsRead::Closed) | Err(()) => break,
                        }
                    }
                }
                Err(()) => {}
            }

            if !SHUTDOWN.load(Ordering::Relaxed) {
                sleep_interruptible(backoff);
                backoff = (backoff * 2).min(max_backoff);
            }
        }
    });
}

// ---------------------------------------------------------------------------
// Background WASAPI RMS Audio Capture Monitor (windows-sys COM Vtables)
// ---------------------------------------------------------------------------

const IID_IMMDEVICE_ENUMERATOR: GUID = GUID::from_u128(0xa95664d2_9614_4f35_a746_de8db63617e6);
const IID_IAUDIO_CLIENT: GUID = GUID::from_u128(0x1cb9ad4c_dbfa_4c32_b178_c2f568a703b2);
const IID_IAUDIO_CAPTURE_CLIENT: GUID = GUID::from_u128(0xc8adbd64_e71e_48a0_a4de_185c395cd317);

fn guid_eq(a: &GUID, b: &GUID) -> bool {
    a.data1 == b.data1 && a.data2 == b.data2 && a.data3 == b.data3 && a.data4 == b.data4
}

#[repr(C)]
struct IUnknownVtbl {
    query_interface:
        unsafe extern "system" fn(*mut c_void, *const GUID, *mut *mut c_void) -> HRESULT,
    add_ref: unsafe extern "system" fn(*mut c_void) -> u32,
    release: unsafe extern "system" fn(*mut c_void) -> u32,
}

#[repr(C)]
struct IMMDeviceEnumeratorVtbl {
    base: IUnknownVtbl,
    enum_audio_endpoints:
        unsafe extern "system" fn(*mut c_void, i32, u32, *mut *mut c_void) -> HRESULT,
    get_default_audio_endpoint:
        unsafe extern "system" fn(*mut c_void, i32, i32, *mut *mut c_void) -> HRESULT,
}

#[repr(C)]
struct IMMDeviceVtbl {
    base: IUnknownVtbl,
    activate: unsafe extern "system" fn(
        *mut c_void,
        *const GUID,
        u32,
        *const c_void,
        *mut *mut c_void,
    ) -> HRESULT,
}

#[repr(C)]
struct IAudioClientVtbl {
    base: IUnknownVtbl,
    initialize: unsafe extern "system" fn(
        *mut c_void,
        i32,
        u32,
        i64,
        i64,
        *const WAVEFORMATEX,
        *const GUID,
    ) -> HRESULT,
    get_buffer_size: unsafe extern "system" fn(*mut c_void, *mut u32) -> HRESULT,
    get_stream_latency: unsafe extern "system" fn(*mut c_void, *mut i64) -> HRESULT,
    get_current_padding: unsafe extern "system" fn(*mut c_void, *mut u32) -> HRESULT,
    is_format_supported: unsafe extern "system" fn(
        *mut c_void,
        i32,
        *const WAVEFORMATEX,
        *mut *mut WAVEFORMATEX,
    ) -> HRESULT,
    get_mix_format: unsafe extern "system" fn(*mut c_void, *mut *mut WAVEFORMATEX) -> HRESULT,
    get_device_period: unsafe extern "system" fn(*mut c_void, *mut i64, *mut i64) -> HRESULT,
    start: unsafe extern "system" fn(*mut c_void) -> HRESULT,
    stop: unsafe extern "system" fn(*mut c_void) -> HRESULT,
    reset: unsafe extern "system" fn(*mut c_void) -> HRESULT,
    set_event_handle: unsafe extern "system" fn(*mut c_void, *mut c_void) -> HRESULT,
    get_service: unsafe extern "system" fn(*mut c_void, *const GUID, *mut *mut c_void) -> HRESULT,
}

#[repr(C)]
struct IAudioCaptureClientVtbl {
    base: IUnknownVtbl,
    get_buffer: unsafe extern "system" fn(
        *mut c_void,
        *mut *mut u8,
        *mut u32,
        *mut u32,
        *mut u64,
        *mut u64,
    ) -> HRESULT,
    release_buffer: unsafe extern "system" fn(*mut c_void, u32) -> HRESULT,
    get_next_packet_size: unsafe extern "system" fn(*mut c_void, *mut u32) -> HRESULT,
}

#[repr(C)]
struct ComInterface<V> {
    vtbl: *const V,
}

struct ComPtr<V>(*mut ComInterface<V>);

impl<V> ComPtr<V> {
    unsafe fn from_raw(raw: *mut c_void) -> Option<Self> {
        if raw.is_null() {
            None
        } else {
            Some(Self(raw as *mut ComInterface<V>))
        }
    }

    fn as_raw(&self) -> *mut c_void {
        self.0 as *mut c_void
    }

    unsafe fn vtable(&self) -> &V {
        &*(*self.0).vtbl
    }
}

impl<V> Drop for ComPtr<V> {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe {
                let unk = &*((*self.0).vtbl as *const IUnknownVtbl);
                (unk.release)(self.0 as *mut c_void);
            }
        }
    }
}

#[derive(Clone, Copy)]
enum SampleFormat {
    Float32,
    Pcm16,
    Pcm32,
}

struct ComTaskMemGuard(*mut WAVEFORMATEX);

impl Drop for ComTaskMemGuard {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe {
                CoTaskMemFree(self.0 as *const c_void);
            }
        }
    }
}

struct ComInitGuard(bool);

impl Drop for ComInitGuard {
    fn drop(&mut self) {
        if self.0 {
            unsafe {
                CoUninitialize();
            }
        }
    }
}

struct WasapiCaptureSession {
    audio_client: ComPtr<IAudioClientVtbl>,
    capture_client: ComPtr<IAudioCaptureClientVtbl>,
    channels: usize,
    sample_format: SampleFormat,
}

impl Drop for WasapiCaptureSession {
    fn drop(&mut self) {
        unsafe {
            let _ = (self.audio_client.vtable().stop)(self.audio_client.as_raw());
        }
    }
}

unsafe fn detect_sample_format(fmt_ptr: *const WAVEFORMATEX) -> Option<(usize, SampleFormat)> {
    if fmt_ptr.is_null() {
        return None;
    }
    let fmt = &*fmt_ptr;
    let channels = fmt.nChannels as usize;
    if channels == 0 {
        return None;
    }
    let tag = fmt.wFormatTag as u32;
    let bits = fmt.wBitsPerSample;

    if tag == WAVE_FORMAT_IEEE_FLOAT && bits == 32 {
        return Some((channels, SampleFormat::Float32));
    }
    if tag == WAVE_FORMAT_PCM {
        return match bits {
            16 => Some((channels, SampleFormat::Pcm16)),
            32 => Some((channels, SampleFormat::Pcm32)),
            _ => None,
        };
    }
    if tag == WAVE_FORMAT_EXTENSIBLE {
        let ext = fmt_ptr as *const WAVEFORMATEXTENSIBLE;
        let sub_fmt = std::ptr::read_unaligned(std::ptr::addr_of!((*ext).SubFormat));
        if guid_eq(&sub_fmt, &KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) && bits == 32 {
            return Some((channels, SampleFormat::Float32));
        }
        if guid_eq(&sub_fmt, &KSDATAFORMAT_SUBTYPE_PCM) {
            return match bits {
                16 => Some((channels, SampleFormat::Pcm16)),
                32 => Some((channels, SampleFormat::Pcm32)),
                _ => None,
            };
        }
    }
    None
}

unsafe fn open_wasapi_capture() -> Result<WasapiCaptureSession, ()> {
    let mut raw_enum: *mut c_void = null_mut();
    let hr = CoCreateInstance(
        &MMDeviceEnumerator,
        null_mut(),
        CLSCTX_ALL,
        &IID_IMMDEVICE_ENUMERATOR,
        &mut raw_enum,
    );
    if hr < 0 {
        return Err(());
    }
    let enumerator = ComPtr::<IMMDeviceEnumeratorVtbl>::from_raw(raw_enum).ok_or(())?;

    let mut raw_dev: *mut c_void = null_mut();
    let hr = (enumerator.vtable().get_default_audio_endpoint)(
        enumerator.as_raw(),
        eCapture,
        eConsole,
        &mut raw_dev,
    );
    if hr < 0 {
        return Err(());
    }
    let device = ComPtr::<IMMDeviceVtbl>::from_raw(raw_dev).ok_or(())?;

    let mut raw_audio: *mut c_void = null_mut();
    let hr = (device.vtable().activate)(
        device.as_raw(),
        &IID_IAUDIO_CLIENT,
        CLSCTX_ALL,
        null(),
        &mut raw_audio,
    );
    if hr < 0 {
        return Err(());
    }
    let audio_client = ComPtr::<IAudioClientVtbl>::from_raw(raw_audio).ok_or(())?;

    let mut fmt_ptr: *mut WAVEFORMATEX = null_mut();
    let hr = (audio_client.vtable().get_mix_format)(audio_client.as_raw(), &mut fmt_ptr);
    if hr < 0 || fmt_ptr.is_null() {
        return Err(());
    }
    let _fmt_guard = ComTaskMemGuard(fmt_ptr);

    let Some((channels, sample_format)) = detect_sample_format(fmt_ptr) else {
        return Err(());
    };

    let hr = (audio_client.vtable().initialize)(
        audio_client.as_raw(),
        AUDCLNT_SHAREMODE_SHARED,
        0,
        1_000_000,
        0,
        fmt_ptr,
        null(),
    );
    if hr < 0 {
        return Err(());
    }

    let mut raw_cap: *mut c_void = null_mut();
    let hr = (audio_client.vtable().get_service)(
        audio_client.as_raw(),
        &IID_IAUDIO_CAPTURE_CLIENT,
        &mut raw_cap,
    );
    if hr < 0 {
        return Err(());
    }
    let capture_client = ComPtr::<IAudioCaptureClientVtbl>::from_raw(raw_cap).ok_or(())?;

    let hr = (audio_client.vtable().start)(audio_client.as_raw());
    if hr < 0 {
        return Err(());
    }

    Ok(WasapiCaptureSession {
        audio_client,
        capture_client,
        channels,
        sample_format,
    })
}

unsafe fn compute_packet_rms(
    data_ptr: *const u8,
    num_frames: u32,
    channels: usize,
    sample_format: SampleFormat,
) -> f32 {
    let total_samples = (num_frames as usize).saturating_mul(channels);
    if total_samples == 0 || data_ptr.is_null() {
        return 0.0;
    }

    let mut sum_sq: f64 = 0.0;
    match sample_format {
        SampleFormat::Float32 => {
            let ptr = data_ptr as *const f32;
            for i in 0..total_samples {
                let s = std::ptr::read_unaligned(ptr.add(i)) as f64;
                if s.is_finite() {
                    sum_sq += s * s;
                }
            }
        }
        SampleFormat::Pcm16 => {
            let ptr = data_ptr as *const i16;
            for i in 0..total_samples {
                let s = std::ptr::read_unaligned(ptr.add(i)) as f64 / 32768.0;
                sum_sq += s * s;
            }
        }
        SampleFormat::Pcm32 => {
            let ptr = data_ptr as *const i32;
            for i in 0..total_samples {
                let s = std::ptr::read_unaligned(ptr.add(i)) as f64 / 2147483648.0;
                sum_sq += s * s;
            }
        }
    }

    (sum_sq / total_samples as f64).sqrt() as f32
}

fn is_listening_state() -> bool {
    let lock = APP.lock().unwrap_or_else(|e| e.into_inner());
    matches!(&*lock, Some(app) if app.state == State::Listening)
}

fn set_mic_volume(vol: f32) {
    let mut lock = APP.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(ref mut app) = *lock {
        app.mic_volume = if vol.is_finite() {
            vol.clamp(0.0, 1.0)
        } else {
            0.0
        };
    }
}

fn start_wasapi_audio_thread() {
    std::thread::spawn(|| {
        let hr = unsafe { CoInitializeEx(null(), COINIT_MULTITHREADED as u32) };
        let _com_guard = ComInitGuard(hr >= 0);

        while !SHUTDOWN.load(Ordering::Relaxed) {
            if !is_listening_state() {
                set_mic_volume(0.0);
                std::thread::sleep(Duration::from_millis(50));
                continue;
            }

            let Ok(session) = (unsafe { open_wasapi_capture() }) else {
                set_mic_volume(0.0);
                sleep_interruptible(Duration::from_millis(250));
                continue;
            };

            while !SHUTDOWN.load(Ordering::Relaxed) && is_listening_state() {
                std::thread::sleep(Duration::from_millis(20));
                let mut max_rms: f32 = 0.0;
                let mut device_ok = true;

                unsafe {
                    loop {
                        let mut packet_frames: u32 = 0;
                        let hr = (session.capture_client.vtable().get_next_packet_size)(
                            session.capture_client.as_raw(),
                            &mut packet_frames,
                        );
                        if hr < 0 {
                            device_ok = false;
                            break;
                        }
                        if packet_frames == 0 {
                            break;
                        }

                        let mut data_ptr: *mut u8 = null_mut();
                        let mut num_frames: u32 = 0;
                        let mut flags: u32 = 0;
                        let hr = (session.capture_client.vtable().get_buffer)(
                            session.capture_client.as_raw(),
                            &mut data_ptr,
                            &mut num_frames,
                            &mut flags,
                            null_mut(),
                            null_mut(),
                        );
                        if hr < 0 {
                            device_ok = false;
                            break;
                        }

                        if num_frames > 0 && (flags & (AUDCLNT_BUFFERFLAGS_SILENT as u32)) == 0 {
                            let rms = compute_packet_rms(
                                data_ptr,
                                num_frames,
                                session.channels,
                                session.sample_format,
                            );
                            if rms > max_rms {
                                max_rms = rms;
                            }
                        }

                        let _ = (session.capture_client.vtable().release_buffer)(
                            session.capture_client.as_raw(),
                            num_frames,
                        );
                    }
                }

                if !device_ok {
                    set_mic_volume(0.0);
                    break;
                }

                let scaled = if max_rms > 0.003 {
                    ((max_rms - 0.003) * 22.0).clamp(0.0, 1.0)
                } else {
                    0.0
                };
                set_mic_volume(scaled);
            }

            drop(session);
            set_mic_volume(0.0);
        }
    });
}

// ---------------------------------------------------------------------------
// Main Entry Point
// ---------------------------------------------------------------------------

fn main() {
    let saved_color = load_saved_color_index();

    *APP.lock().unwrap_or_else(|e| e.into_inner()) = Some(AppState {
        state: State::Idle,
        color_idx: saved_color,
        width: IDLE_W,
        height: IDLE_H,
        applied_size: (IDLE_W, IDLE_H),
        wave_time: 0.0,
        smoothed_volume: 0.0,
        mic_volume: 0.0,
        ws_voice_level: 0.0,
        last_ws_voice: None,
        step_label: "Thinking...".to_string(),
        progress_pct: 0.0,
        last_interaction: Instant::now(),
    });

    unsafe {
        let hinstance = GetModuleHandleW(null_mut());
        let class_name: Vec<u16> = "MakimaNativeDynamicIslandClass\0".encode_utf16().collect();
        let window_title: Vec<u16> = "NEURIX AI Dynamic Island\0".encode_utf16().collect();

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
            window_title.as_ptr(),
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

        if hwnd.is_null() {
            return;
        }

        GLOBAL_HWND.store(hwnd as usize, Ordering::SeqCst);

        // Hardware DWM Transparency: colorkey becomes 100% transparent directly to desktop
        SetLayeredWindowAttributes(hwnd, COLOR_KEY, 0, LWA_COLORKEY);

        // Register Global Hotkey Alt+Space
        RegisterHotKey(hwnd, 1, MOD_ALT, VK_SPACE as u32);

        // 30ms animation timer (33 FPS)
        SetTimer(hwnd, 1, 30, None);

        ShowWindow(hwnd, SW_SHOW);

        start_ws_hud_thread();
        start_wasapi_audio_thread();

        let mut msg: MSG = std::mem::zeroed();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            DispatchMessageW(&msg);
        }

        SHUTDOWN.store(true, Ordering::SeqCst);
        GLOBAL_HWND.store(0, Ordering::SeqCst);
    }
}

// ---------------------------------------------------------------------------
// Unit Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn island_settings_accepts_wave_color_and_legacy_alias() {
        let primary: IslandSettings =
            serde_json::from_str(r##"{"wave_color":"#38BDF8"}"##).unwrap();
        assert_eq!(primary.wave_color, "#38BDF8");

        let legacy: IslandSettings =
            serde_json::from_str(r##"{"wave_color_hex":"#34d399"}"##).unwrap();
        assert_eq!(legacy.wave_color, "#34d399");
        assert_eq!(match_swatch_index(r##"{"wave_color_hex":"#34d399"}"##), 2);
        assert_eq!(match_swatch_index(r##"{"wave_color":"#invalid"}"##), 0);

        let serialized = serde_json::to_string(&primary).unwrap();
        assert!(serialized.contains("\"wave_color\""));
        assert!(!serialized.contains("wave_color_hex"));
    }

    #[test]
    fn hud_url_resolution_handles_valid_invalid_and_fallback_ports() {
        assert_eq!(
            resolve_hud_ws_url_from(None, None),
            "ws://127.0.0.1:8080/ws/hud"
        );
        assert_eq!(
            resolve_hud_ws_url_from(Some("8099"), None),
            "ws://127.0.0.1:8099/ws/hud"
        );
        assert_eq!(
            resolve_hud_ws_url_from(Some("bad"), Some("9001")),
            "ws://127.0.0.1:8080/ws/hud"
        );
        assert_eq!(
            resolve_hud_ws_url_from(Some("0"), None),
            "ws://127.0.0.1:8080/ws/hud"
        );
        assert_eq!(
            resolve_hud_ws_url_from(Some("70000"), None),
            "ws://127.0.0.1:8080/ws/hud"
        );
        assert_eq!(
            resolve_hud_ws_url_from(Some(""), Some("8123")),
            "ws://127.0.0.1:8123/ws/hud"
        );
    }

    #[test]
    fn hud_event_parsing_and_progress_normalization() {
        assert_eq!(normalize_progress(Some(0.4), 0.1), 0.4);
        assert_eq!(normalize_progress(Some(50.0), 0.1), 0.5);
        assert_eq!(normalize_progress(Some(150.0), 0.1), 1.0);
        assert_eq!(normalize_progress(Some(-2.0), 0.1), 0.0);
        assert_eq!(normalize_progress(Some(f64::NAN), 0.25), 0.25);
        assert_eq!(normalize_progress(None, 0.25), 0.25);

        let ev1 = parse_hud_event(r#"{"type":"thinking_start","label":"Planning","progress":20}"#);
        assert_eq!(
            ev1,
            Some(HudEvent::Thinking {
                label: "Planning".to_string(),
                progress: 0.2
            })
        );

        let ev2 = parse_hud_event(r#"{"type":"tool_progress","tool":"web_search","label":null,"progress":null}"#);
        assert_eq!(
            ev2,
            Some(HudEvent::Thinking {
                label: "Running web_search...".to_string(),
                progress: 0.5
            })
        );

        assert_eq!(parse_hud_event(r#"{"type":"run_end"}"#), Some(HudEvent::RunEnd));
        assert_eq!(
            parse_hud_event(r#"{"type":"voice_level","level":0.75}"#),
            Some(HudEvent::VoiceLevel { level: 0.75 })
        );
        assert_eq!(
            parse_hud_event(r#"{"type":"tts_speaking"}"#),
            Some(HudEvent::VoiceLevel { level: 0.5 })
        );
        assert_eq!(parse_hud_event("not json"), None);
        assert_eq!(parse_hud_event("[]"), None);
    }

    #[test]
    fn rfc6455_accept_key_and_url_parsing() {
        assert_eq!(
            compute_ws_accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
        );

        assert_eq!(
            parse_ws_url("ws://127.0.0.1:8080/ws/hud"),
            Some(ParsedWsUrl {
                host: "127.0.0.1".to_string(),
                port: 8080,
                path: "/ws/hud".to_string(),
                host_header: "127.0.0.1:8080".to_string(),
            })
        );
        assert_eq!(
            parse_ws_url("ws://[::1]:9000/ws/hud"),
            Some(ParsedWsUrl {
                host: "::1".to_string(),
                port: 9000,
                path: "/ws/hud".to_string(),
                host_header: "[::1]:9000".to_string(),
            })
        );
        assert_eq!(parse_ws_url("wss://127.0.0.1:8080/ws/hud"), None);
        assert_eq!(parse_ws_url("ws://127.0.0.1:0/ws/hud"), None);
    }

    #[test]
    fn rfc6455_frame_encode_decode_and_handshake_validation() {
        let mask = [0x37, 0xfa, 0x21, 0x3d];
        let encoded = encode_ws_frame(true, 0x1, b"Hello", mask);
        assert_eq!(encoded[0], 0x81);
        assert_eq!(encoded[1], 0x85);
        let mut partial = encoded[..3].to_vec();
        assert_eq!(try_decode_ws_frame(&mut partial).unwrap(), None);
        partial.extend_from_slice(&encoded[3..]);
        let decoded = try_decode_ws_frame(&mut partial).unwrap().unwrap();
        assert!(decoded.fin);
        assert_eq!(decoded.opcode, 0x1);
        assert_eq!(decoded.payload, b"Hello");
        assert!(partial.is_empty());

        // 16-bit extended length (unmasked server frame)
        let body = vec![b'x'; 300];
        let mut srv_frame = vec![0x81, 126];
        srv_frame.extend_from_slice(&(300u16).to_be_bytes());
        srv_frame.extend_from_slice(&body);
        let decoded_big = try_decode_ws_frame(&mut srv_frame).unwrap().unwrap();
        assert_eq!(decoded_big.payload.len(), 300);
        assert!(srv_frame.is_empty());

        // Handshake validation
        let ok_resp = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n";
        assert!(validate_handshake_response(ok_resp, "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=").is_ok());

        let bad_accept = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: wrong\r\n\r\n";
        assert!(validate_handshake_response(bad_accept, "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=").is_err());

        let non_101 = b"HTTP/1.1 403 Forbidden\r\n\r\n";
        assert!(validate_handshake_response(non_101, "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=").is_err());
    }

    #[test]
    fn rfc6455_loopback_handshake_ping_pong_and_fragmentation() {
        use std::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();

        let srv = std::thread::spawn(move || {
            let (mut sock, _) = listener.accept().unwrap();
            let mut req_buf = Vec::new();
            let mut tmp = [0u8; 1024];
            loop {
                let n = sock.read(&mut tmp).unwrap();
                assert!(n > 0);
                req_buf.extend_from_slice(&tmp[..n]);
                if find_header_end(&req_buf).is_some() {
                    break;
                }
            }
            let req_str = std::str::from_utf8(&req_buf).unwrap();
            assert!(req_str.starts_with("GET /ws/hud HTTP/1.1\r\n"));
            assert!(req_str.contains("x-makima-token: tok_123\r\n"));
            let sec_key = req_str
                .lines()
                .find_map(|line| {
                    let (k, v) = line.split_once(':')?;
                    if k.trim().eq_ignore_ascii_case("sec-websocket-key") {
                        Some(v.trim().to_string())
                    } else {
                        None
                    }
                })
                .unwrap();

            let accept = compute_ws_accept_key(&sec_key);
            let resp = format!(
                "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {}\r\n\r\n",
                accept
            );
            sock.write_all(resp.as_bytes()).unwrap();

            // Send unmasked Ping ("ping")
            sock.write_all(&[0x89, 0x04, b'p', b'i', b'n', b'g']).unwrap();

            // Read client's masked Pong
            let mut pong_buf = Vec::new();
            let pong = loop {
                if let Some(frame) = try_decode_ws_frame(&mut pong_buf).unwrap() {
                    break frame;
                }
                let n = sock.read(&mut tmp).unwrap();
                assert!(n > 0);
                pong_buf.extend_from_slice(&tmp[..n]);
            };
            assert!(pong.fin);
            assert_eq!(pong.opcode, 0xA);
            assert_eq!(pong.payload, b"ping");

            // Send fragmented text message
            let part1 = br#"{"type":"thinking_start","#;
            let part2 = br#""label":"Indexing","progress":40}"#;
            let mut f1 = vec![0x01, part1.len() as u8];
            f1.extend_from_slice(part1);
            let mut f2 = vec![0x80, part2.len() as u8];
            f2.extend_from_slice(part2);
            sock.write_all(&f1).unwrap();
            sock.write_all(&f2).unwrap();

            // Send run_end and Close
            let end_msg = br#"{"type":"run_end"}"#;
            let mut f3 = vec![0x81, end_msg.len() as u8];
            f3.extend_from_slice(end_msg);
            sock.write_all(&f3).unwrap();
            sock.write_all(&[0x88, 0x00]).unwrap();
        });

        let url = format!("ws://127.0.0.1:{}/ws/hud", port);
        let mut client = WsClient::connect(&url, Some("tok_123")).unwrap();

        let msg1 = match client.read_message().unwrap() {
            WsRead::Text(t) => t,
            WsRead::Closed => panic!("unexpected close"),
        };
        assert_eq!(
            parse_hud_event(&msg1),
            Some(HudEvent::Thinking {
                label: "Indexing".to_string(),
                progress: 0.4
            })
        );

        let msg2 = match client.read_message().unwrap() {
            WsRead::Text(t) => t,
            WsRead::Closed => panic!("unexpected close"),
        };
        assert_eq!(parse_hud_event(&msg2), Some(HudEvent::RunEnd));

        assert!(matches!(client.read_message().unwrap(), WsRead::Closed));
        srv.join().unwrap();
    }
}
