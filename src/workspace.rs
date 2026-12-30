//! niri 的工作区活动窗口不受独占键盘焦点的浮层影响。只在工作区或空闲状态变化时通知宿主。
use super::Event;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    io::{self, BufRead, BufReader, Write},
    os::unix::net::UnixStream,
    sync::mpsc::Sender,
    thread,
    time::Duration,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Focus {
    pub id: u64,
    pub empty: bool,
}

#[derive(Default)]
struct Workspaces {
    focused: Option<u64>,
    empty: BTreeMap<u64, bool>,
}

fn empty(window: &Value) -> Option<bool> {
    match window {
        Value::Null => Some(true),
        id if id.is_u64() => Some(false),
        _ => None,
    }
}

impl Workspaces {
    fn focus(&self) -> Option<Focus> {
        let id = self.focused?;
        Some(Focus {
            id,
            empty: *self.empty.get(&id)?,
        })
    }

    fn update(&mut self, event: &Value) {
        if let Some(rows) = event["WorkspacesChanged"]["workspaces"].as_array() {
            self.empty.clear();
            self.focused = None;
            for row in rows {
                let Some(id) = row["id"].as_u64() else {
                    continue;
                };
                if let Some(is_empty) = row.get("active_window_id").and_then(empty) {
                    self.empty.insert(id, is_empty);
                }
                if row["is_focused"] == true {
                    self.focused = Some(id);
                }
            }
        } else if let Some(change) = event.get("WorkspaceActiveWindowChanged") {
            if let Some(id) = change["workspace_id"].as_u64()
                && let Some(slot) = self.empty.get_mut(&id)
                && let Some(is_empty) = change.get("active_window_id").and_then(empty)
            {
                *slot = is_empty;
            }
        } else if let Some(activation) = event.get("WorkspaceActivated")
            && activation["focused"] == true
        {
            self.focused = activation["id"].as_u64();
        }
    }
}

/// 等首份快照入队再开始读按键，避免启动时的 A 落到错误的目标。
pub fn subscribe(mut session: UnixStream, tx: Sender<Event>) -> io::Result<()> {
    session.set_read_timeout(Some(Duration::from_secs(3)))?;
    writeln!(session, "{}", json!("EventStream"))?;
    let mut reader = BufReader::new(session);
    let mut state = Workspaces::default();
    let mut line = String::new();
    loop {
        line.clear();
        if reader.read_line(&mut line)? == 0 {
            return Err(io::Error::other("未收到 niri 工作区快照"));
        }
        let event: Value = serde_json::from_str(&line)?;
        if event.get("Err").is_some() {
            return Err(io::Error::other("niri 拒绝了事件订阅"));
        }
        if event["WorkspacesChanged"]["workspaces"].is_array() {
            state.update(&event);
            break;
        }
    }
    reader.get_ref().set_read_timeout(None)?;
    let _ = tx.send(Event::Workspace(state.focus()));
    thread::spawn(move || {
        loop {
            line.clear();
            match reader.read_line(&mut line) {
                Ok(0) | Err(_) => break,
                Ok(_) => {}
            }
            // 标题、窗口布局和指针等无关变化无需构造 JSON 对象。
            if line.contains("\"WindowFocusChanged\"") {
                let id = serde_json::from_str::<Value>(&line)
                    .ok()
                    .and_then(|v| v["WindowFocusChanged"]["id"].as_u64());
                if tx.send(Event::FocusChanged(id)).is_err() {
                    return;
                }
                continue;
            }
            if !line.contains("\"Workspace") {
                continue;
            }
            let Ok(event) = serde_json::from_str(&line) else {
                continue;
            };
            let before = state.focus();
            state.update(&event);
            if before != state.focus() && tx.send(Event::Workspace(state.focus())).is_err() {
                return;
            }
        }
        let _ = tx.send(Event::Stop);
    });
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn missing_information_is_not_an_empty_workspace() {
        let mut state = Workspaces::default();
        for row in [
            json!({"id":1, "is_focused":true}),
            json!({"id":1, "is_focused":true,"active_window_id":"unknown"}),
            json!({"id":1, "is_focused":false,"active_window_id":null}),
        ] {
            state.update(&json!({"WorkspacesChanged":{"workspaces":[row]}}));
            assert_eq!(state.focus(), None);
        }
    }

    #[test]
    fn background_changes_wait_for_focus() {
        let mut state = Workspaces::default();
        state.update(&json!({"WorkspacesChanged":{"workspaces":[
            {"id":1,"is_focused":true,"active_window_id":18},
            {"id":2,"is_focused":false,"active_window_id":9},
        ]}}));
        let original = Some(Focus {
            id: 1,
            empty: false,
        });
        for change in [
            json!({"WorkspaceActiveWindowChanged":{"workspace_id":2,"active_window_id":null}}),
            json!({"WorkspaceActivated":{"id":2,"focused":false}}),
            json!({"WindowFocusChanged":{"id":null}}),
            json!({"WorkspaceActiveWindowChanged":{"workspace_id":1,"active_window_id":27}}),
        ] {
            state.update(&change);
            assert_eq!(state.focus(), original);
        }
        state.update(&json!({"WorkspaceActivated":{"id":2,"focused":true}}));
        assert_eq!(state.focus(), Some(Focus { id: 2, empty: true }));
    }
}
