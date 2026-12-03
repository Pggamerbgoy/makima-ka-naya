use std::env;
use std::mem::zeroed;
use serde::{Deserialize, Serialize};

use windows_sys::Win32::Foundation::{CloseHandle, INVALID_HANDLE_VALUE, FILETIME};
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};
use windows_sys::Win32::System::ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS};
use windows_sys::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
use windows_sys::Win32::System::Threading::{
    GetCurrentProcessId, GetProcessTimes, OpenProcess, QueryFullProcessImageNameW, TerminateProcess,
    PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_TERMINATE,
};

#[derive(Debug, Serialize, Deserialize, Clone)]
struct ProcessItem {
    pid: u32,
    name: String,
    cpu_percent: f64,
    memory_percent: f64,
    memory_mb: Option<f64>,
    status: String,
    username: String,
    create_time: Option<f64>,
}

#[derive(Debug, Serialize, Deserialize)]
struct ProcessDetailResponse {
    success: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pid: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    exe: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cmdline: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    status: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cpu_percent: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    memory_percent: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    memory_rss_mb: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    memory_vms_mb: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    num_threads: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    num_handles: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    parent_pid: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    username: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    create_time: Option<f64>,
}

#[derive(Debug, Serialize, Deserialize)]
struct TerminateResponse {
    success: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pid: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    action: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    message: Option<String>,
}

fn get_total_ram_bytes() -> u64 {
    unsafe {
        let mut mem_stat = zeroed::<MEMORYSTATUSEX>();
        mem_stat.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        if GlobalMemoryStatusEx(&mut mem_stat) != 0 {
            mem_stat.ullTotalPhys
        } else {
            16 * 1024 * 1024 * 1024
        }
    }
}

fn utf16_to_string(slice: &[u16]) -> String {
    let len = slice.iter().position(|&c| c == 0).unwrap_or(slice.len());
    String::from_utf16_lossy(&slice[..len])
}

fn get_process_metrics(pid: u32, total_ram: u64) -> (f64, Option<f64>, Option<f64>, Option<f64>, f64) {
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if handle.is_null() || handle == INVALID_HANDLE_VALUE {
            return (0.0, None, None, None, 0.0);
        }
        let mut pmc = zeroed::<PROCESS_MEMORY_COUNTERS>();
        pmc.cb = std::mem::size_of::<PROCESS_MEMORY_COUNTERS>() as u32;
        let mut rss_mb = None;
        let mut vms_mb = None;
        let mut mem_pct = 0.0;
        if K32GetProcessMemoryInfo(handle, &mut pmc, pmc.cb) != 0 {
            let rss_bytes = pmc.WorkingSetSize;
            let vms_bytes = pmc.PagefileUsage;
            let mb = (rss_bytes as f64) / (1024.0 * 1024.0);
            rss_mb = Some((mb * 100.0).round() / 100.0);
            let v_mb = (vms_bytes as f64) / (1024.0 * 1024.0);
            vms_mb = Some((v_mb * 100.0).round() / 100.0);
            if total_ram > 0 {
                let pct = (rss_bytes as f64 / total_ram as f64) * 100.0;
                mem_pct = (pct * 100.0).round() / 100.0;
            }
        }
        let mut create_time = zeroed::<FILETIME>();
        let mut exit_time = zeroed::<FILETIME>();
        let mut kernel_time = zeroed::<FILETIME>();
        let mut user_time = zeroed::<FILETIME>();
        let mut unix_create_time = None;
        let mut cpu_time_ms = 0.0;
        if GetProcessTimes(handle, &mut create_time, &mut exit_time, &mut kernel_time, &mut user_time) != 0 {
            let ft_val = ((create_time.dwHighDateTime as u64) << 32) | (create_time.dwLowDateTime as u64);
            if ft_val > 116444736000000000 {
                let unix_100ns = ft_val - 116444736000000000;
                unix_create_time = Some((unix_100ns as f64) / 10_000_000.0);
            }
            let k_val = ((kernel_time.dwHighDateTime as u64) << 32) | (kernel_time.dwLowDateTime as u64);
            let u_val = ((user_time.dwHighDateTime as u64) << 32) | (user_time.dwLowDateTime as u64);
            cpu_time_ms = ((k_val + u_val) as f64) / 10_000.0;
        }
        CloseHandle(handle);
        (mem_pct, rss_mb, vms_mb, unix_create_time, cpu_time_ms)
    }
}

fn get_process_exe(pid: u32) -> Option<String> {
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if handle.is_null() || handle == INVALID_HANDLE_VALUE {
            return None;
        }
        let mut buf = [0u16; 1024];
        let mut size = buf.len() as u32;
        let res = QueryFullProcessImageNameW(handle, 0, buf.as_mut_ptr(), &mut size);
        CloseHandle(handle);
        if res != 0 && size > 0 {
            Some(utf16_to_string(&buf[..size as usize]))
        } else {
            None
        }
    }
}

fn list_all_processes(total_ram: u64) -> Vec<(ProcessItem, u32, f64)> {
    let mut results = Vec::new();
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snapshot.is_null() || snapshot == INVALID_HANDLE_VALUE {
            return results;
        }

        let mut entry = zeroed::<PROCESSENTRY32W>();
        entry.dwSize = std::mem::size_of::<PROCESSENTRY32W>() as u32;

        if Process32FirstW(snapshot, &mut entry) != 0 {
            loop {
                let pid = entry.th32ProcessID;
                let name = utf16_to_string(&entry.szExeFile);
                let (mem_pct, rss_mb, _vms_mb, ctime, cpu_ms) = get_process_metrics(pid, total_ram);
                let cpu_pct = if cpu_ms > 0.0 {
                    ((cpu_ms / 1000.0 * 10.0).round()) / 10.0
                } else {
                    0.0
                };
                results.push((
                    ProcessItem {
                        pid,
                        name,
                        cpu_percent: cpu_pct,
                        memory_percent: mem_pct,
                        memory_mb: rss_mb,
                        status: "running".to_string(),
                        username: String::new(),
                        create_time: ctime,
                    },
                    entry.th32ParentProcessID,
                    cpu_ms,
                ));

                if Process32NextW(snapshot, &mut entry) == 0 {
                    break;
                }
            }
        }
        CloseHandle(snapshot);
    }
    results
}

fn handle_list(args: &[String]) {
    let mut limit: usize = 20;
    let mut sort_by = "cpu".to_string();

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--limit" => {
                if i + 1 < args.len() {
                    limit = args[i + 1].parse().unwrap_or(20);
                    i += 1;
                }
            }
            "--sort-by" => {
                if i + 1 < args.len() {
                    sort_by = args[i + 1].to_lowercase();
                    i += 1;
                }
            }
            _ => {}
        }
        i += 1;
    }

    let total_ram = get_total_ram_bytes();
    let mut raw_procs = list_all_processes(total_ram);

    match sort_by.as_str() {
        "memory" | "ram" | "mem" | "memory_percent" => {
            raw_procs.sort_by(|a, b| b.0.memory_percent.partial_cmp(&a.0.memory_percent).unwrap_or(std::cmp::Ordering::Equal));
        }
        "pid" => {
            raw_procs.sort_by_key(|p| p.0.pid);
        }
        "name" => {
            raw_procs.sort_by(|a, b| a.0.name.to_lowercase().cmp(&b.0.name.to_lowercase()));
        }
        _ => {
            // CPU sorting: sort by total CPU time (or percent)
            raw_procs.sort_by(|a, b| b.2.partial_cmp(&a.2).unwrap_or(std::cmp::Ordering::Equal));
        }
    }

    let mut items: Vec<ProcessItem> = raw_procs.into_iter().map(|(item, _, _)| item).collect();
    if limit > 0 && limit < items.len() {
        items.truncate(limit);
    }

    println!("{}", serde_json::to_string(&items).unwrap_or_else(|_| "[]".to_string()));
}

fn handle_info(args: &[String]) {
    let mut target_pid: Option<u32> = None;
    let mut target_name: Option<String> = None;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--pid" => {
                if i + 1 < args.len() {
                    target_pid = args[i + 1].parse().ok();
                    i += 1;
                }
            }
            "--name" => {
                if i + 1 < args.len() {
                    target_name = Some(args[i + 1].clone());
                    i += 1;
                }
            }
            _ => {}
        }
        i += 1;
    }

    let total_ram = get_total_ram_bytes();
    let all_procs = list_all_processes(total_ram);

    let found = if let Some(pid) = target_pid {
        all_procs.into_iter().find(|(p, _, _)| p.pid == pid)
    } else if let Some(ref name) = target_name {
        let q = name.to_lowercase();
        // Exact match first, then substring
        let exact = all_procs.iter().find(|(p, _, _)| {
            let pn = p.name.to_lowercase();
            pn == q || pn == format!("{}.exe", q)
        });
        if let Some(item) = exact {
            Some(item.clone())
        } else {
            all_procs.into_iter().find(|(p, _, _)| p.name.to_lowercase().contains(&q))
        }
    } else {
        None
    };

    if let Some((item, parent_pid, _cpu_ms)) = found {
        let exe = get_process_exe(item.pid);
        let (_, rss_mb, vms_mb, _, _) = get_process_metrics(item.pid, total_ram);
        let resp = ProcessDetailResponse {
            success: true,
            error: None,
            pid: Some(item.pid),
            name: Some(item.name),
            exe,
            cmdline: Some(Vec::new()),
            status: Some(item.status),
            cpu_percent: Some(item.cpu_percent),
            memory_percent: Some(item.memory_percent),
            memory_rss_mb: rss_mb,
            memory_vms_mb: vms_mb,
            num_threads: None,
            num_handles: None,
            parent_pid: Some(parent_pid),
            username: None,
            create_time: item.create_time,
        };
        println!("{}", serde_json::to_string(&resp).unwrap());
    } else {
        let msg = if let Some(pid) = target_pid {
            format!("No process found with PID {}.", pid)
        } else if let Some(name) = target_name {
            format!("No running process found matching name '{}'.", name)
        } else {
            "Either 'pid' or 'name' parameter must be provided.".to_string()
        };
        let resp = ProcessDetailResponse {
            success: false,
            error: Some(msg),
            pid: None,
            name: None,
            exe: None,
            cmdline: None,
            status: None,
            cpu_percent: None,
            memory_percent: None,
            memory_rss_mb: None,
            memory_vms_mb: None,
            num_threads: None,
            num_handles: None,
            parent_pid: None,
            username: None,
            create_time: None,
        };
        println!("{}", serde_json::to_string(&resp).unwrap());
    }
}

fn handle_terminate(args: &[String]) {
    let mut target_pid: Option<u32> = None;
    let mut target_name: Option<String> = None;
    let mut force = false;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--pid" => {
                if i + 1 < args.len() {
                    target_pid = args[i + 1].parse().ok();
                    i += 1;
                }
            }
            "--name" => {
                if i + 1 < args.len() {
                    target_name = Some(args[i + 1].clone());
                    i += 1;
                }
            }
            "--force" => {
                force = true;
            }
            _ => {}
        }
        i += 1;
    }

    let my_pid = unsafe { GetCurrentProcessId() };

    let total_ram = get_total_ram_bytes();
    let all_procs = list_all_processes(total_ram);

    let target = if let Some(pid) = target_pid {
        all_procs.into_iter().find(|(p, _, _)| p.pid == pid)
    } else if let Some(ref name) = target_name {
        let q = name.to_lowercase();
        let exact = all_procs.iter().find(|(p, _, _)| {
            let pn = p.name.to_lowercase();
            pn == q || pn == format!("{}.exe", q)
        });
        if let Some(item) = exact {
            Some(item.clone())
        } else {
            all_procs.into_iter().find(|(p, _, _)| p.name.to_lowercase().contains(&q))
        }
    } else {
        None
    };

    let (item, _, _) = match target {
        Some(t) => t,
        None => {
            let msg = if let Some(pid) = target_pid {
                format!("No running process found with PID {}.", pid)
            } else if let Some(name) = target_name {
                format!("No running process found matching name '{}'.", name)
            } else {
                "Either 'pid' or 'name' parameter must be provided.".to_string()
            };
            let resp = TerminateResponse {
                success: false,
                error: Some(msg),
                pid: None,
                name: None,
                action: None,
                message: None,
            };
            println!("{}", serde_json::to_string(&resp).unwrap());
            return;
        }
    };

    let pid = item.pid;
    let name = item.name.clone();

    // Security guard: protect PID 0 (System Idle), PID 4 (System), and self
    if pid == 0 || pid == 4 {
        let resp = TerminateResponse {
            success: false,
            error: Some(format!("Cannot terminate protected system process (PID {}).", pid)),
            pid: Some(pid),
            name: Some(name),
            action: None,
            message: None,
        };
        println!("{}", serde_json::to_string(&resp).unwrap());
        return;
    }

    if pid == my_pid {
        let resp = TerminateResponse {
            success: false,
            error: Some(format!("Cannot terminate the current Makima process (PID {}).", pid)),
            pid: Some(pid),
            name: Some(name),
            action: None,
            message: None,
        };
        println!("{}", serde_json::to_string(&resp).unwrap());
        return;
    }

    unsafe {
        let handle = OpenProcess(PROCESS_TERMINATE, 0, pid);
        if handle.is_null() || handle == INVALID_HANDLE_VALUE {
            let resp = TerminateResponse {
                success: false,
                error: Some(format!("Access denied terminating process '{}' (PID: {}). Administrator privileges may be required.", name, pid)),
                pid: Some(pid),
                name: Some(name),
                action: None,
                message: None,
            };
            println!("{}", serde_json::to_string(&resp).unwrap());
            return;
        }

        let term_res = TerminateProcess(handle, 1);
        CloseHandle(handle);

        let action = if force { "killed (force)" } else { "terminated" };
        if term_res != 0 {
            let resp = TerminateResponse {
                success: true,
                error: None,
                pid: Some(pid),
                name: Some(name.clone()),
                action: Some(action.to_string()),
                message: Some(format!("Successfully {} process '{}' (PID: {}).", action, name, pid)),
            };
            println!("{}", serde_json::to_string(&resp).unwrap());
        } else {
            let resp = TerminateResponse {
                success: false,
                error: Some(format!("Failed to terminate process '{}' (PID: {}).", name, pid)),
                pid: Some(pid),
                name: Some(name),
                action: Some(action.to_string()),
                message: None,
            };
            println!("{}", serde_json::to_string(&resp).unwrap());
        }
    }
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        eprintln!("Usage: makima_proc <list|info|terminate> [options]");
        std::process::exit(1);
    }

    match args[1].as_str() {
        "list" => handle_list(&args[2..]),
        "info" => handle_info(&args[2..]),
        "terminate" => handle_terminate(&args[2..]),
        _ => {
            eprintln!("Unknown command: {}", args[1]);
            std::process::exit(1);
        }
    }
}
