//! foot 的一个窗口对应一个 Linux 终端会话。仅在有操作或需要上下文时查询前台进程组。
use super::Event;
use serde_json::{Value, json};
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

#[derive(Debug, PartialEq, Eq)]
pub struct Target {
    foot: u32,
    process: Process,
    pub executable: String,
}

struct Session {
    app_id: String,
    root: Option<Process>,
    readline: bool,
    vim: Option<(Process, UnixStream)>,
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

pub struct Terminals {
    socket: PathBuf,
    sessions: BTreeMap<u32, Session>,
    pending: Option<(Process, Instant, String)>,
}

fn address() -> io::Result<PathBuf> {
    let mut path =
        env::var_os("NIRI_SOCKET").ok_or_else(|| io::Error::other("缺少 NIRI_SOCKET"))?;
    path.push(".ab");
    Ok(path.into())
}

/// 仅由 Readline 的固定绑定调用。不从命令行或环境传递语音文本。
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
    let home = PathBuf::from(
        env::var_os("AB_DE_HOME").ok_or_else(|| io::Error::other("缺少 AB_DE_HOME"))?,
    );
    let bash = name == "bash" && args.len() == 0 && home.join("bash.rc").is_file();
    if bash {
        cmd.arg("--rcfile").arg(home.join("bash.rc"));
    } else if name == "vim" && home.join("vim.vim").is_file() {
        cmd.args([
            "--cmd",
            r#"execute "source " . fnameescape($AB_DE_HOME . "/vim.vim")"#,
        ]);
    }
    let socket = address()?;
    let mut stream = UnixStream::connect(&socket)?;
    stream.write_all(if bash { b"B" } else { b"R" })?;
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

impl Terminals {
    pub fn listen(tx: Sender<Event>) -> io::Result<Self> {
        let socket = address()?;
        let listener = UnixListener::bind(&socket)?;
        thread::spawn(move || {
            for result in listener.incoming() {
                let Ok(stream) = result else { break };
                if tx.send(Event::Connection(stream)).is_err() {
                    break;
                }
            }
        });
        Ok(Self {
            socket,
            sessions: BTreeMap::new(),
            pending: None,
        })
    }

    pub fn track(&mut self, pid: u32, id: &str) {
        self.sessions.insert(
            pid,
            Session {
                app_id: format!("ab.{id}"),
                root: None,
                readline: false,
                vim: None,
            },
        );
    }

    pub fn remove(&mut self, pid: u32) {
        self.sessions.remove(&pid);
    }

    /// 通道不能指定 PID，也不能向宿主提交命令。只有上下文查询需要宿主返回数据。
    pub fn receive(&mut self, mut stream: UnixStream) -> io::Result<Option<UnixStream>> {
        let timeout = Some(Duration::from_millis(100));
        stream.set_read_timeout(timeout)?;
        stream.set_write_timeout(timeout)?;
        let mut tag = [0];
        stream.read_exact(&mut tag)?;
        if tag == *b"C" {
            return Ok(Some(stream));
        }
        let Some(s) = peer(&stream).and_then(stat) else {
            return Ok(None);
        };
        match tag[0] {
            b'T' => {
                if let Some((process, time, text)) = self.pending.take()
                    && time.elapsed() < Duration::from_secs(1)
                    && s.session == process.pid
                    && s.group == process.pid
                    && s.foreground == process.pid
                    && stat(process.pid).is_some_and(|p| p.process == process)
                {
                    stream.write_all(text.as_bytes())?;
                }
            }
            b'R' | b'B' if s.session == s.process.pid && s.tty != 0 => {
                if let Some(session) = self.sessions.get_mut(&s.parent)
                    && session.root.is_none()
                {
                    session.root = Some(s.process);
                    session.readline = tag[0] == b'B';
                }
            }
            b'V' => {
                if let Some(session) = self
                    .sessions
                    .values_mut()
                    .find(|t| t.root.is_some_and(|p| p.pid == s.session))
                    && session.foreground() == Some(s.process)
                {
                    session.vim = Some((s.process, stream));
                }
            }
            _ => {}
        }
        Ok(None)
    }

    pub fn read_line(&mut self, target: &Target, text: &str) -> io::Result<()> {
        self.pending = Some((target.process, Instant::now(), text.to_owned()));
        if Command::new("wtype")
            .args(["-k", "F7"])
            .status()
            .is_ok_and(|s| s.success())
        {
            return Ok(());
        }
        self.pending = None;
        Err(io::Error::other("无法请求 Readline 输入"))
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
            foot,
            process,
            executable: path.file_name()?.to_str()?.into(),
        })
    }

    pub fn state(&mut self, target: &Target) -> Value {
        let session = self.sessions.get_mut(&target.foot).unwrap();
        if target.executable == "bash" && Some(target.process) == session.root && session.readline {
            return json!({"readline":true});
        }
        if let Some((pid, stream)) = &mut session.vim
            && *pid == target.process
            && target.is_vim()
        {
            match mode(stream) {
                Ok(mode) => return json!({"mode":mode}),
                Err(e) => {
                    if !matches!(
                        e.kind(),
                        io::ErrorKind::UnexpectedEof
                            | io::ErrorKind::BrokenPipe
                            | io::ErrorKind::ConnectionReset
                    ) {
                        eprintln!("Vim 状态不可用 {e}");
                    }
                    // 不复用超时连接，迟到的响应不能用于下一次按键。
                    session.vim = None;
                }
            }
        }
        json!({})
    }

    pub fn vim(&mut self, target: &Target, command: &str) -> io::Result<()> {
        if let Some((pid, stream)) = &mut self.sessions.get_mut(&target.foot).unwrap().vim
            && *pid == target.process
        {
            writeln!(stream, "{command}")?;
        }
        Ok(())
    }
}

impl Target {
    pub fn standalone(&self, app: &str, window: &Value) -> bool {
        window["app_id"] == format!("ab.{app}")
            && stat(self.process.pid)
                .is_some_and(|s| s.process == self.process && s.session == self.process.pid)
    }

    pub fn is_vim(&self) -> bool {
        matches!(self.executable.as_str(), "vim" | "vim.basic")
    }
}

fn mode(stream: &mut UnixStream) -> io::Result<String> {
    stream.write_all(b"mode\n")?;
    let mut response = String::new();
    if BufReader::new(stream.take(16)).read_line(&mut response)? == 0 {
        return Err(io::ErrorKind::UnexpectedEof.into());
    }
    match response.as_str() {
        "normal\n" | "insert\n" | "unknown\n" => Ok(response.trim().into()),
        _ => Err(io::Error::other("无效的 Vim 模式")),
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
    fn vim_state_is_not_guessed() {
        for input in ["normal\n", "insert\n", "unknown\n", "normal", "i\n"] {
            let (mut client, mut server) = UnixStream::pair().unwrap();
            server.write_all(input.as_bytes()).unwrap();
            server.shutdown(std::net::Shutdown::Write).unwrap();
            assert_eq!(
                mode(&mut client).is_ok(),
                matches!(input, "normal\n" | "insert\n" | "unknown\n")
            );
        }
    }
}
