#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use std::{
    io::{self, Read, Write},
    net::{TcpListener, TcpStream},
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};
use tauri::{path::BaseDirectory, AppHandle, Manager, State};
use uuid::Uuid;

#[derive(Clone, Serialize, Default)]
struct BackendConfig {
    online: bool,
    base_url: Option<String>,
    token: Option<String>,
    error: Option<String>,
}

#[derive(Default)]
struct BackendInner {
    child: Option<Child>,
    #[cfg(windows)]
    job: Option<ChildJob>,
    config: BackendConfig,
}

#[derive(Default)]
struct BackendManager {
    inner: Mutex<BackendInner>,
}

impl BackendManager {
    fn config(&self) -> BackendConfig {
        let mut inner = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(child) = inner.child.as_mut() {
            if matches!(child.try_wait(), Ok(Some(_)) | Err(_)) {
                inner.child = None;
                #[cfg(windows)]
                { inner.job = None; }
                inner.config = BackendConfig {
                    error: Some("The local accounting service stopped. Restart it to continue.".into()),
                    ..BackendConfig::default()
                };
            }
        }
        inner.config.clone()
    }

    fn set_error(&self, message: &str) {
        let mut inner = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        inner.config = BackendConfig { error: Some(message.into()), ..BackendConfig::default() };
    }

    fn start(&self, app: &AppHandle) -> Result<(), String> {
        self.stop();
        let app_data = app.path().app_data_dir().map_err(|_| "The app data directory is unavailable.")?;
        std::fs::create_dir_all(&app_data).map_err(|_| "The app data directory could not be prepared.")?;
        let executable = backend_executable(app)?;
        if !executable.is_file() {
            return Err("The bundled accounting backend is missing. Reinstall the application.".into());
        }

        let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(|_| "A local backend port could not be reserved.")?;
        let port = listener.local_addr().map_err(|_| "A local backend port could not be reserved.")?.port();
        drop(listener);
        let token = Uuid::new_v4().simple().to_string();
        let base_url = format!("http://127.0.0.1:{port}");
        let mut command = Command::new(executable);
        command
            .env("ACCOUNTING_APP_DATA_DIR", &app_data)
            .env("ACCOUNTING_API_TOKEN", &token)
            .env("ACCOUNTING_BIND_HOST", "127.0.0.1")
            .env("ACCOUNTING_BIND_PORT", port.to_string())
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(windows)]
        { use std::os::windows::process::CommandExt; command.creation_flags(0x08000000); }
        let mut child = command.spawn().map_err(|_| "The bundled accounting service could not start.")?;
        #[cfg(windows)]
        let job = match ChildJob::assign(&child) {
            Ok(job) => job,
            Err(_) => { let _ = child.kill(); let _ = child.wait(); return Err("The accounting service process could not be supervised.".into()); }
        };
        {
            let mut inner = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            inner.child = Some(child);
            #[cfg(windows)]
            { inner.job = Some(job); }
            inner.config = BackendConfig { error: Some("Starting the local accounting service…".into()), ..BackendConfig::default() };
        }

        let deadline = Instant::now() + Duration::from_secs(25);
        while Instant::now() < deadline {
            {
                let mut inner = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
                if let Some(child) = inner.child.as_mut() {
                    if matches!(child.try_wait(), Ok(Some(_)) | Err(_)) {
                        inner.child = None;
                        #[cfg(windows)]
                        { inner.job = None; }
                        return Err("The local accounting service exited during startup.".into());
                    }
                } else {
                    return Err("The local accounting service exited during startup.".into());
                }
            }
            let ready = match health_check(port, &token) {
                Ok(ready) => ready,
                Err(message) => {
                    self.stop();
                    return Err(message.into());
                }
            };
            if ready {
                let mut inner = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
                inner.config = BackendConfig { online: true, base_url: Some(base_url), token: Some(token), error: None };
                return Ok(());
            }
            thread::sleep(Duration::from_millis(150));
        }
        self.stop();
        Err("The local accounting service did not become ready in time.".into())
    }

    fn stop(&self) {
        let mut inner = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let shutdown = inner.config.base_url.clone().zip(inner.config.token.clone());
        if let Some(child) = inner.child.as_mut() {
            if let Some((url, token)) = shutdown {
                let _ = send_shutdown(&url, &token);
            }
            let deadline = Instant::now() + Duration::from_secs(3);
            loop {
                match child.try_wait() {
                    Ok(Some(_)) => break,
                    Err(_) => break,
                    Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
                    Ok(None) => { let _ = child.kill(); let _ = child.wait(); break; }
                }
            }
        }
        inner.child = None;
        #[cfg(windows)]
        { inner.job = None; }
        inner.config = BackendConfig::default();
    }
}

#[tauri::command]
fn backend_config(manager: State<'_, BackendManager>) -> BackendConfig { manager.config() }

#[tauri::command]
fn restart_backend(app: AppHandle, manager: State<'_, BackendManager>) -> BackendConfig {
    match manager.start(&app) {
        Ok(()) => manager.config(),
        Err(message) => { manager.set_error(&message); manager.config() }
    }
}

/// What "Check for updates" found. The check is only ever started by the person; the app never looks on its own.
#[derive(Serialize)]
struct UpdateInfo {
    current: String,
    available: Option<String>,
    notes: Option<String>,
}

fn update_error(error: tauri_plugin_updater::Error) -> String {
    use tauri_plugin_updater::Error;
    match error {
        Error::Reqwest(_) | Error::Network(_) => "The update server could not be reached. Check the internet connection and try again.".into(),
        Error::ReleaseNotFound => "No published release was found.".into(),
        Error::Minisign(_) | Error::SignatureUtf8(_) | Error::Base64(_) | Error::SignedVersionMismatch { .. } | Error::MissingSignedVersion =>"The update was refused: its signature does not match this app's key.".into(),
        _ => "The update check failed. Try again later, or download the installer from the Releases page.".into(),
    }
}

#[tauri::command]
async fn check_for_update(app: AppHandle) -> Result<UpdateInfo, String> {
    use tauri_plugin_updater::UpdaterExt;
    let current = app.package_info().version.to_string();
    let update = app.updater().map_err(update_error)?.check().await.map_err(update_error)?;
    Ok(UpdateInfo { current, available: update.as_ref().map(|u| u.version.clone()), notes: update.and_then(|u| u.body) })
}

/// Downloads, verifies and installs `version`. The local service is stopped first so the installer can replace it,
/// then Windows Installer takes over and the app closes.
#[tauri::command]
async fn install_update(app: AppHandle, version: String) -> Result<(), String> {
    use tauri_plugin_updater::UpdaterExt;
    let handle = app.clone();
    let updater = app
        .updater_builder()
        .on_before_exit(move || handle.state::<BackendManager>().stop())
        .build()
        .map_err(update_error)?;
    let update = updater.check().await.map_err(update_error)?.ok_or("The app is already up to date.")?;
    if update.version != version {
        return Err(format!("A different version ({}) is now available. Check again before installing.", update.version));
    }
    update.download_and_install(|_, _| {}, || {}).await.map_err(update_error)
}

fn backend_executable(app: &AppHandle) -> Result<PathBuf, String> {
    if cfg!(debug_assertions) {
        Ok(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../build/backend/accounting-backend.exe"))
    } else {
        app.path().resolve("accounting-backend.exe", BaseDirectory::Resource)
            .map_err(|_| "The packaged accounting backend could not be located.".into())
    }
}

fn loopback_permission_message(error: &io::Error) -> Option<&'static str> {
    (error.kind() == io::ErrorKind::PermissionDenied)
        .then_some("Windows denied local loopback access to the accounting service.")
}

fn health_check(port: u16, token: &str) -> Result<bool, &'static str> {
    let address = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = match TcpStream::connect_timeout(&address, Duration::from_millis(350)) {
        Ok(stream) => stream,
        Err(error) => return match loopback_permission_message(&error) {
            Some(message) => Err(message),
            None => Ok(false),
        },
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(350)));
    let request = format!("GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n\r\n");
    if let Err(error) = stream.write_all(request.as_bytes()) {
        if let Some(message) = loopback_permission_message(&error) {
            return Err(message);
        }
        return Ok(false);
    }
    let mut response = String::new();
    match stream.read_to_string(&mut response) {
        Ok(_) => Ok(response.starts_with("HTTP/1.1 200")),
        Err(error) => match loopback_permission_message(&error) {
            Some(message) => Err(message),
            None => Ok(false),
        },
    }
}

fn send_shutdown(url: &str, token: &str) -> std::io::Result<()> {
    let port: u16 = url.rsplit(':').next().and_then(|v| v.parse().ok()).ok_or(std::io::ErrorKind::InvalidInput)?;
    let address = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(500))?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
    write!(stream, "POST /_internal/shutdown HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")?;
    let mut response = [0u8; 256];
    let _ = stream.read(&mut response);
    Ok(())
}

#[cfg(windows)]
struct ChildJob(windows_sys::Win32::Foundation::HANDLE);

#[cfg(windows)]
unsafe impl Send for ChildJob {}

#[cfg(windows)]
impl ChildJob {
    fn assign(child: &Child) -> std::io::Result<Self> {
        use std::{mem::{size_of, zeroed}, os::windows::io::AsRawHandle};
        use windows_sys::Win32::{
            Foundation::{CloseHandle, HANDLE},
            System::JobObjects::{AssignProcessToJobObject, CreateJobObjectW, SetInformationJobObject, JobObjectExtendedLimitInformation, JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE},
        };
        unsafe {
            let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if handle.is_null() { return Err(std::io::Error::last_os_error()); }
            let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let configured = SetInformationJobObject(handle, JobObjectExtendedLimitInformation, &limits as *const _ as *const _, size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32);
            let assigned = configured != 0 && AssignProcessToJobObject(handle, child.as_raw_handle() as HANDLE) != 0;
            if !assigned { let error = std::io::Error::last_os_error(); CloseHandle(handle); return Err(error); }
            Ok(Self(handle))
        }
    }
}

#[cfg(windows)]
impl Drop for ChildJob {
    fn drop(&mut self) { unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0); } }
}

fn main() {
    let app = tauri::Builder::default()
        .manage(BackendManager::default())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![backend_config, restart_backend, check_for_update, install_update])
        .setup(|app| {
            let manager = app.state::<BackendManager>();
            if let Err(message) = manager.start(app.handle()) { manager.set_error(&message); }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("failed to build Accounting Intelligence");
    app.run(|handle, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            handle.state::<BackendManager>().stop();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn health_check_reports_explicit_loopback_permission_denial() {
        let error = io::Error::from_raw_os_error(10013);
        assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
        assert_eq!(
            loopback_permission_message(&error),
            Some("Windows denied local loopback access to the accounting service.")
        );
    }

    #[test]
    fn health_check_does_not_treat_connection_refusal_as_ready() {
        let error = io::Error::from(io::ErrorKind::ConnectionRefused);
        assert_eq!(loopback_permission_message(&error), None);
    }
}

