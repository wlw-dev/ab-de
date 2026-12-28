//! 文本入口只传递请求和回执。确认只能来自桌面浮层，连接断开即撤销本次请求。
use super::{Event, terminal};
use serde_json::Value;
use std::{
    io::{self, BufRead, BufReader, Read, Write},
    net::Shutdown,
    os::unix::net::UnixStream,
    sync::mpsc::Sender,
    thread,
    time::Duration,
};

fn question(source: impl Read) -> io::Result<String> {
    let mut line = String::new();
    BufReader::new(source.take(4098)).read_line(&mut line)?;
    let text = line.trim();
    if line.len() > 4097
        || text.is_empty()
        || text.len() > 4096
        || text.chars().any(char::is_control)
    {
        return Err(io::Error::other("请输入单行问题（最多 4096 字节）"));
    }
    Ok(text.into())
}

pub fn ask() -> io::Result<()> {
    let text = question(io::stdin())?;
    let mut conn = UnixStream::connect(terminal::address()?)?;
    conn.set_read_timeout(Some(Duration::from_secs(85)))?;
    writeln!(conn, "Q{text}")?;
    for line in BufReader::new(conn).lines() {
        let reply: Value = serde_json::from_str(&line?)?;
        // 禁止模型返回的终端转义序列改变本地界面。
        if let Some(s) = reply["value"].as_str() {
            println!(
                "{}",
                s.chars().filter(|c| !c.is_control()).collect::<String>()
            );
        }
        match reply["kind"].as_str() {
            Some("answer" | "done") => return Ok(()),
            Some("pending") => continue,
            _ => return Err(io::Error::other("未执行")),
        }
    }
    Err(io::Error::other("已取消或助手已退出"))
}

pub struct Client(pub UnixStream);

impl Drop for Client {
    fn drop(&mut self) {
        let _ = self.0.shutdown(Shutdown::Both);
    }
}

impl Client {
    pub fn request(&mut self, id: u64, tx: Sender<Event>) -> io::Result<String> {
        let text = question(&self.0)?;
        let mut monitor = self.0.try_clone()?;
        monitor.set_read_timeout(Some(Duration::from_secs(80)))?;
        thread::spawn(move || {
            let _ = monitor.read(&mut [0]);
            let _ = tx.send(Event::VoiceClosed(id));
        });
        Ok(text)
    }

    pub fn send(&mut self, data: &Value) {
        let _ = writeln!(self.0, "{data}");
    }
}

#[test]
fn one_line_bounded_request() {
    assert_eq!(question("请求\n第二行".as_bytes()).unwrap(), "请求");
    for bad in ["  ", "x\0y", "x\u{1b}[2J", &"x".repeat(4097)] {
        assert!(question(bad.as_bytes()).is_err());
    }
}
