//! foot 的一个窗口对应一个 Linux 终端会话。仅在有操作或需要上下文时查询前台进程组。
use super::Event;
use ab_core::Recipe;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicU64, Ordering},
};
use std::{
    collections::BTreeMap,
    env, fs,
    io::{self, BufRead, BufReader, Read, Write},
    os::unix::{
        net::{UnixListener, UnixStream},
        process::CommandExt,
    },
    path::PathBuf,
    process::Command,
    sync::mpsc::Sender,
    thread,
    time::{Duration, Instant},
};

static NEXT: AtomicU64 = AtomicU64::new(1);
const BRIDGE: &str = "ab.bridge@1";
fn deny() -> io::Error {
    io::Error::other("应用连接或请求已失效")
}
fn image(p: Process) -> Option<PathBuf> {
    fs::read_link(format!("/proc/{}/exe", p.pid)).ok()
}
fn helper(p: Process) -> bool {
    image(p).is_some_and(|x| env::current_exe().ok().as_ref() == Some(&x))
}
fn line(stream: &mut UnixStream) -> io::Result<Value> {
    let mut s = String::new();
    BufReader::new(stream.take(8193)).read_line(&mut s)?;
    if !s.ends_with('\n') || s.len() > 8192 {
        return Err(deny());
    }
    Ok(serde_json::from_str(&s)?)
}
pub struct Connection {
    owner: Process,
    tty: i32,
    session: u32,
    epoch: u64,
    package: Value,
    stream: Mutex<Option<UnixStream>>,
}
impl Connection {
    pub fn request(&self, mut req: Value) -> io::Result<Value> {
        let mut lock = self.stream.try_lock().map_err(|_| deny())?;
        let channel = lock.as_mut().ok_or_else(deny)?;
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        req["id"] = id.into();
        req["epoch"] = self.epoch.into();
        req["deadline_ms"] = json!(
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_err(io::Error::other)?
                .as_millis()
                + 100
        );
        if req.to_string().len() >= 8192 {
            return Err(deny());
        }
        let start = Instant::now();
        let reply = writeln!(channel, "{req}").and_then(|_| line(channel));
        if let Ok(reply) = reply
            && reply["id"] == id
            && reply["epoch"] == self.epoch
            && start.elapsed() <= Duration::from_millis(100)
        {
            return if reply["ok"] == true {
                Ok(reply)
            } else {
                Err(deny())
            };
        }
        lock.take();
        Err(io::Error::new(io::ErrorKind::TimedOut, "未收到关联回执"))
    }
    pub fn live(&self) -> bool {
        stat(self.owner.pid).is_some_and(|s| {
            s.process == self.owner
                && s.foreground == self.owner.pid
                && s.group == self.owner.pid
                && s.tty == self.tty
                && s.session == self.session
        }) && image(self.owner)
            .is_some_and(|p| self.package["executable"] == p.to_str().unwrap_or(""))
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Process {
    pid: u32,
    start: u64,
}

#[derive(Debug)]
struct Stat {
    process: Process,
    parent: u32,
    group: u32,
    session: u32,
    tty: i32,
    foreground: u32,
}

fn stat(pid: u32) -> Option<Stat> {
    let data = fs::read(format!("/proc/{pid}/stat")).ok()?;
    parse(pid, &data)
}

fn parse(pid: u32, data: &[u8]) -> Option<Stat> {
    // comm 可包含右括号、换行和非 UTF-8 字节。只解析最后一个右括号之后的数值。
    let end = data.iter().rposition(|&c| c == b')')?;
    let mut fields = std::str::from_utf8(&data[end + 1..])
        .ok()?
        .split_ascii_whitespace();
    let state = fields.next()?;
    if matches!(state, "Z" | "X" | "T" | "t") {
        return None;
    }
    let parent = fields.next()?.parse().ok()?;
    let group = fields.next()?.parse().ok()?;
    let session = fields.next()?.parse().ok()?;
    let tty = fields.next()?.parse().ok()?;
    let foreground = fields.next()?.parse().ok()?;
    let start = fields.nth(13)?.parse().ok()?;
    Some(Stat {
        process: Process { pid, start },
        parent,
        group,
        session,
        tty,
        foreground,
    })
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Target {
    epoch: u64,
    foot: u32,
    process: Process,
    pub executable: String,
}

struct Session {
    app_id: String,
    root: Option<Process>,
    link: Option<Arc<Connection>>,
    pull: Option<Arc<Connection>>,
}

impl Session {
    fn foreground(&self) -> Option<Process> {
        let root = self.root?;
        let session = stat(root.pid)?;
        if session.process != root || session.session != root.pid || session.tty == 0 {
            return None;
        }
        let pid = session.foreground;
        let fg = if pid == root.pid {
            session
        } else {
            let fg = stat(pid)?;
            if fg.tty != session.tty || fg.session != root.pid {
                return None;
            }
            fg
        };
        (pid == fg.group && pid == fg.foreground).then_some(fg.process)
    }
}

type Job = Box<dyn FnOnce() -> io::Result<()> + Send>;
pub struct Terminals {
    work: std::sync::mpsc::SyncSender<Job>,
    socket: PathBuf,
    pub generation: Option<PathBuf>,
    pub policy: Value,
    pub focus: Arc<AtomicU64>,
    sessions: BTreeMap<u32, Session>,
    pending: Option<(Target, Instant, String, u64)>,
}

pub(super) fn address() -> io::Result<PathBuf> {
    let mut path =
        env::var_os("NIRI_SOCKET").ok_or_else(|| io::Error::other("缺少 NIRI_SOCKET"))?;
    path.push(".ab");
    Ok(path.into())
}

pub fn ready() -> io::Result<()> {
    let mut s = UnixStream::connect(address()?)?;
    s.set_read_timeout(Some(Duration::from_secs(2)))?;
    s.write_all(b"P")?;
    writeln!(
        s,
        "{}",
        json!({"protocol":BRIDGE,"fields":[],"capabilities":["terminal.exec","input.text"]})
    )?;
    s.read_exact(&mut [0])
}
/// 仅由固定绑定调用。不从命令行或环境传递语音文本。
pub fn read_text() -> io::Result<()> {
    let mut stream = UnixStream::connect(address()?)?;
    stream.set_read_timeout(Some(Duration::from_secs(1)))?;
    stream.write_all(b"T")?;
    let mut text = String::new();
    stream.read_to_string(&mut text)?;
    print!("{text}");
    Ok(())
}

pub fn context() -> io::Result<()> {
    let mut stream = UnixStream::connect(address()?)?;
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    stream.write_all(b"C")?;
    let mut response = String::new();
    BufReader::new(stream).read_line(&mut response)?;
    let value: Value = serde_json::from_str(&response)?;
    println!("{value}");
    Ok(())
}

/// 由 foot 在新 PTY 上启动。注册后 exec，保持会话首进程 PID，不驻留代理。
pub fn exec() -> io::Result<()> {
    let mut args = env::args_os().skip(2);
    let name = args
        .next()
        .ok_or_else(|| io::Error::other("缺少终端程序"))?;
    let mut cmd = Command::new(&name);
    if let Some(root) = env::var_os("AB_BRIDGE_ROOT") {
        let mut path = vec![PathBuf::from(root).join("bin")];
        path.extend(env::split_paths(&env::var_os("PATH").unwrap_or_default()));
        cmd.env("PATH", env::join_paths(path).map_err(io::Error::other)?);
    }
    let socket = address()?;
    let mut stream = UnixStream::connect(&socket)?;
    stream.write_all(b"R")?;
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    stream.read_exact(&mut [0])?;
    drop(stream);
    Err(cmd.args(args).env("AB_TERMINAL_SOCKET", socket).exec())
}

#[cfg(target_os = "linux")]
fn peer(stream: &UnixStream) -> Option<u32> {
    use std::os::fd::AsRawFd;
    let mut creds = libc::ucred {
        pid: 0,
        uid: 0,
        gid: 0,
    };
    let mut size = size_of::<libc::ucred>() as libc::socklen_t;
    // SAFETY: stream 在系统调用期间有效，缓冲区及长度对应 Linux SO_PEERCRED。
    let result = unsafe {
        libc::getsockopt(
            stream.as_raw_fd(),
            libc::SOL_SOCKET,
            libc::SO_PEERCRED,
            (&raw mut creds).cast(),
            &mut size,
        )
    };
    (result == 0 && size as usize == size_of::<libc::ucred>()).then_some(creds.pid as u32)
}

#[cfg(not(target_os = "linux"))]
fn peer(_: &UnixStream) -> Option<u32> {
    None
}

pub enum Query {
    Audio(bool, UnixStream),
    Menu,
    Actions,
    Context(UnixStream),
    Ask(super::assistant::Client),
}

impl Terminals {
    pub fn listen(tx: Sender<Event>) -> io::Result<Self> {
        let socket = address()?;
        let listener = UnixListener::bind(&socket)?;
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&socket, fs::Permissions::from_mode(0o600))?;
        thread::spawn(move || {
            for result in listener.incoming() {
                let Ok(stream) = result else { break };
                if tx.send(Event::Connection(stream)).is_err() {
                    break;
                }
            }
        });
        let generation = super::data_root().and_then(|p| p.join("current").canonicalize().ok());
        let mut policy = json!({});
        if let Some(root) = &generation {
            // 缺失或损坏的授权不能让原生桌面一起失效，也不能绕过受管目录。
            policy = fs::read(root.join("policy.json"))
                .ok()
                .and_then(|data| serde_json::from_slice::<Value>(&data).ok())
                .filter(|value| value["apps"].is_object())
                .unwrap_or_else(|| json!({}));
            // 整个受管 PATH 同时启用或停用。损坏的可选组件不能阻止普通终端启动。
            let checked = (|| -> io::Result<()> {
                let packages = policy["packages"].as_object().ok_or_else(deny)?;
                let bin = root.join("bin");
                if !bin.symlink_metadata()?.is_dir()
                    || fs::read_dir(&bin)?.count() != packages.len()
                {
                    return Err(deny());
                }
                for (id, pkg) in packages {
                    let program = pkg["program"].as_str().ok_or_else(deny)?;
                    for (path, key) in [
                        (root.join("code").join(id), "sha256"),
                        (root.join("bin").join(program), "wrapper"),
                    ] {
                        if !path.symlink_metadata()?.is_file()
                            || pkg[key] != format!("{:x}", Sha256::digest(fs::read(&path)?))
                        {
                            return Err(deny());
                        }
                    }
                }
                Ok(())
            })();
            if let Err(e) = checked {
                eprintln!("受管桥接校验失败，本会话停用桥接 {e}");
                policy["packages"] = json!({});
            }
        }
        let (work, rx) = std::sync::mpsc::sync_channel::<Job>(8);
        thread::spawn(move || {
            for job in rx {
                if let Err(e) = job() {
                    eprintln!("操作未完成 {e}")
                }
            }
        });
        Ok(Self {
            work,
            generation,
            policy,
            focus: Arc::new(AtomicU64::new(0)),
            socket,
            sessions: BTreeMap::new(),
            pending: None,
        })
    }

    pub fn submit(&self, job: impl FnOnce() -> io::Result<()> + Send + 'static) -> io::Result<()> {
        self.work.try_send(Box::new(job)).map_err(|_| deny())
    }
    pub fn invalidate(&mut self) {
        self.focus.fetch_add(1, Ordering::AcqRel);
        self.pending = None;
    }
    pub fn track(&mut self, pid: u32, id: &str) {
        self.sessions.insert(
            pid,
            Session {
                app_id: format!("ab.{id}"),
                root: None,
                link: None,
                pull: None,
            },
        );
    }

    pub fn remove(&mut self, pid: u32) {
        self.sessions.remove(&pid);
    }

    /// 查询和文本请求均不能指定 PID、提交可执行命令或授权。
    pub fn receive(&mut self, mut stream: UnixStream) -> io::Result<Option<Query>> {
        let timeout = Some(Duration::from_millis(100));
        stream.set_read_timeout(timeout)?;
        stream.set_write_timeout(timeout)?;
        let mut tag = [0];
        stream.read_exact(&mut tag)?;
        if matches!(tag[0], b'D' | b'G') {
            stream.set_read_timeout(None)?;
            return Ok(Some(Query::Audio(tag[0] == b'G', stream)));
        }
        if tag == *b"K" {
            return Ok(Some(Query::Actions));
        }
        if tag == *b"M" {
            return Ok(Some(Query::Menu));
        }
        if tag == *b"C" {
            return Ok(Some(Query::Context(stream)));
        }
        if tag == *b"Q" {
            return Ok(Some(Query::Ask(super::assistant::Client(stream))));
        }
        let Some(s) = peer(&stream).and_then(stat) else {
            return Ok(None);
        };
        match tag[0] {
            b'T' if helper(s.process) => {
                if let Some((target, time, payload, focus)) = self.pending.take()
                    && time.elapsed() < Duration::from_secs(1)
                    && focus == self.focus.load(Ordering::Acquire)
                    && s.session == target.process.pid
                    && s.group == target.process.pid
                    && s.foreground == s.group
                    && self.target(&super::focused()?).as_ref() == Some(&target)
                {
                    stream.write_all(payload.as_bytes())?;
                }
            }
            b'R' if helper(s.process) && s.session == s.process.pid && s.tty != 0 => {
                if let Some(session) = self.sessions.get_mut(&s.parent)
                    && session.root.is_none()
                {
                    session.root = Some(s.process);
                    stream.write_all(b"+")?;
                }
            }
            b'P' | b'H' => {
                let pull = tag[0] == b'P';
                let hello = line(&mut stream)?;
                let Some(session) = self
                    .sessions
                    .values_mut()
                    .find(|t| t.root.is_some_and(|r| r.pid == s.session))
                else {
                    return Ok(None);
                };
                let owner = session.foreground().ok_or_else(deny)?;
                if (pull && (!helper(s.process) || Some(owner) != session.root || s.tty == 0))
                    || (!pull && s.process != owner)
                {
                    return Err(deny());
                }
                let path = image(owner).ok_or_else(deny)?;
                let pkg = self.policy["packages"]
                    .as_object()
                    .and_then(|p| {
                        p.values().find(|x| {
                            x["executable"] == path.to_str().unwrap_or("")
                                && x["transport"] == if pull { "pull" } else { "rpc" }
                                && hello["protocol"] == BRIDGE
                                && hello["capabilities"] == x["capabilities"]
                                && hello["fields"] == x["fields"]
                        })
                    })
                    .ok_or_else(deny)?;
                let file = self
                    .generation
                    .as_ref()
                    .ok_or_else(deny)?
                    .join("code")
                    .join(pkg["id"].as_str().ok_or_else(deny)?);
                let origin = format!("AB_BRIDGE_FILE={}", file.display());
                if !fs::read(format!("/proc/{}/environ", owner.pid))?
                    .split(|&b| b == 0)
                    .any(|e| e == origin.as_bytes())
                {
                    return Err(deny());
                }
                if pull {
                    stream.write_all(b"+")?
                }
                let link = Arc::new(Connection {
                    owner,
                    tty: s.tty,
                    session: s.session,
                    epoch: NEXT.fetch_add(1, Ordering::Relaxed),
                    package: pkg.clone(),
                    stream: Mutex::new((!pull).then_some(stream)),
                });
                if pull {
                    session.pull = Some(link)
                } else {
                    session.link = Some(link)
                }
                self.invalidate();
            }
            _ => {}
        }
        Ok(None)
    }
    // 在有界队列中重新定位及交付。普通输入无需等待外部键盘工具退出。
    pub fn send_key(&self, target: Option<&Target>, window: &Value, key: &str) -> io::Result<()> {
        let expected = window.clone();
        let target = target.cloned();
        let key = key.to_owned();
        let focus = self.focus.clone();
        let epoch = focus.load(Ordering::Acquire);
        let start = Instant::now();
        self.submit(move || {
            let w = super::focused()?;
            if start.elapsed() >= Duration::from_millis(150)
                || focus.load(Ordering::Acquire) != epoch
                || ["id", "app_id", "pid"]
                    .iter()
                    .any(|k| expected[*k] != w[*k])
            {
                return Err(deny());
            }
            if let Some(t) = target {
                let s = stat(t.process.pid).ok_or_else(deny)?;
                if s.process != t.process
                    || s.tty == 0
                    || s.foreground != s.process.pid
                    || s.group != s.foreground
                    || image(s.process)
                        .as_deref()
                        .and_then(|p| p.file_name())
                        .and_then(|v| v.to_str())
                        != Some(t.executable.as_str())
                {
                    return Err(deny());
                }
            }
            if Command::new("wtype").args(["-k", &key]).status()?.success() {
                Ok(())
            } else {
                Err(deny())
            }
        })
    }
    pub fn deliver(&mut self, t: &Target, payload: String) -> io::Result<()> {
        if self
            .pending
            .as_ref()
            .is_some_and(|(_, time, _, _)| time.elapsed() < Duration::from_secs(1))
        {
            return Err(deny());
        }
        let w = super::focused()?;
        if self.target(&w).as_ref() != Some(t) {
            return Err(deny());
        }
        self.send_key(Some(t), &w, "F7")?;
        self.pending = Some((
            t.clone(),
            Instant::now(),
            payload,
            self.focus.load(Ordering::Acquire),
        ));
        Ok(())
    }
    pub fn trusted(&self, app: &Recipe) -> bool {
        self.policy["apps"][&app.id]["digest"] == app.source_digest
    }
    pub fn connection(&self, app: &Recipe, t: &Target, method: &str) -> Option<Arc<Connection>> {
        if !self.trusted(app) {
            return None;
        }
        let session = self.sessions.get(&t.foot)?;
        let c = session
            .link
            .iter()
            .chain(&session.pull)
            .find(|c| c.owner == t.process && c.epoch == t.epoch)?;
        let bridges = app.definition.as_ref()?["bridges"].as_array()?;
        let ok = bridges.iter().any(|b| {
            b["id"] == c.package["id"]
                && b["version"] == c.package["version"]
                && b["capabilities"]
                    .as_array()
                    .is_some_and(|a| a.iter().any(|v| v == method))
        });
        (ok && c.live() && (c.pull() || c.stream.try_lock().is_ok_and(|v| v.is_some())))
            .then(|| Arc::clone(c))
    }
    pub fn owns(&self, window: &Value) -> bool {
        window["pid"]
            .as_u64()
            .and_then(|pid| u32::try_from(pid).ok())
            .is_some_and(|pid| self.sessions.contains_key(&pid))
    }

    pub fn target(&self, window: &Value) -> Option<Target> {
        let foot = u32::try_from(window["pid"].as_u64()?).ok()?;
        let session = self.sessions.get(&foot)?;
        if window["app_id"] != session.app_id {
            return None;
        }
        let process = session.foreground()?;
        let path = fs::read_link(format!("/proc/{}/exe", process.pid)).ok()?;
        Some(Target {
            epoch: session
                .link
                .iter()
                .chain(&session.pull)
                .find(|c| c.owner == process)
                .map_or(0, |c| c.epoch),
            foot,
            process,
            executable: path.file_name()?.to_str()?.into(),
        })
    }
}
impl Connection {
    pub fn pull(&self) -> bool {
        self.package["transport"] == "pull"
    }
    pub fn provides(&self, name: &str) -> bool {
        self.package["fields"]
            .as_array()
            .is_some_and(|v| v.iter().any(|x| x == name))
    }
}
impl Target {
    pub fn standalone(&self, app: &str, window: &Value) -> bool {
        window["app_id"] == format!("ab.{app}")
            && stat(self.process.pid)
                .is_some_and(|s| s.process == self.process && s.session == self.process.pid)
    }
}
impl Drop for Terminals {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.socket);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stat_identity_and_job_control() {
        let data = b"41 (a ) \xff ) S 19 41 41 34817 56 0 1 2 3 4 5 6 7 8 9 10 11 12 123456 14";
        let s = parse(41, data).unwrap();
        assert_eq!(
            s.process,
            Process {
                pid: 41,
                start: 123456
            }
        );
        assert_eq!(
            (s.parent, s.session, s.group, s.tty, s.foreground),
            (19, 41, 41, 34817, 56)
        );
        for state in ["Z", "T", "t", "X"] {
            assert!(
                parse(
                    41,
                    format!(
                        "41 (old) {state} 19 41 41 34817 56 0 1 2 3 4 5 6 7 8 9 10 11 12 123456 14"
                    )
                    .as_bytes()
                )
                .is_none()
            );
        }
        assert!(parse(41, b"41 (partial) S 19").is_none());
    }

    #[test]
    fn bounded_replies() {
        for raw in ["{}", "{bad}\n", &"a".repeat(8200)] {
            let (mut a, mut b) = UnixStream::pair().unwrap();
            let data = raw.to_owned();
            thread::spawn(move || {
                let _ = b.write_all(data.as_bytes());
            });
            assert!(line(&mut a).is_err());
        }
    }
}
