//! 只接收显式选择的 evdev 节点与逻辑键表。设备发现和板级兼容选项由系统提供。
use super::Event;
use ab_core::{Route, route};
use std::{
    collections::BTreeMap,
    env, fs,
    io::{self, BufRead, Read},
    sync::mpsc::Sender,
    thread,
};

type KeyMap = BTreeMap<u16, String>;

fn parse_map(text: &str) -> io::Result<KeyMap> {
    let mut map = KeyMap::new();
    for (i, line) in text.lines().enumerate() {
        let mut fields = line.split('#').next().unwrap().split_whitespace();
        let Some(code) = fields.next() else { continue };
        let invalid = || {
            io::Error::new(
                io::ErrorKind::InvalidData,
                format!("键表第 {} 行无效或重复", i + 1),
            )
        };
        let code = code.parse::<u16>().map_err(|_| invalid())?;
        let key = fields.next().ok_or_else(invalid)?;
        if fields.next().is_some()
            || route(key, false) == Route::Unassigned
            || map.insert(code, key.into()).is_some()
        {
            return Err(invalid());
        }
    }
    if map.is_empty() {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "键表为空"));
    }
    Ok(map)
}

pub enum Source {
    Stdin,
    Evdev(fs::File, KeyMap),
}

impl Source {
    pub fn open() -> io::Result<Option<Self>> {
        if env::args().any(|arg| arg == "--stdin") {
            return Ok(Some(Self::Stdin));
        }
        match (env::var_os("AB_INPUT_DEVICE"), env::var_os("AB_INPUT_MAP")) {
            (None, None) => Ok(None),
            (Some(device), Some(path)) => {
                let map = parse_map(&fs::read_to_string(path)?)?;
                Ok(Some(Self::Evdev(fs::File::open(device)?, map)))
            }
            _ => Err(io::Error::other(
                "请同时设置 AB_INPUT_DEVICE 和 AB_INPUT_MAP",
            )),
        }
    }

    fn read(self, tx: &Sender<Event>) -> io::Result<()> {
        match self {
            Self::Stdin => {
                for line in io::stdin().lock().lines() {
                    let line = line?;
                    if tx
                        .send(Event::Key(
                            line.trim_start_matches('-').into(),
                            !line.starts_with('-'),
                        ))
                        .is_err()
                    {
                        break;
                    }
                }
            }
            Self::Evdev(mut file, map) => {
                // 64 位 Linux input_event，忽略时间戳，阻塞等待下一条事件。
                let mut buf = [0u8; 24];
                loop {
                    file.read_exact(&mut buf)?;
                    if let Some((key, down)) = decode(&buf, &map)
                        && tx.send(Event::Key(key.into(), down)).is_err()
                    {
                        break;
                    }
                }
            }
        }
        Ok(())
    }
}

fn decode<'a>(buf: &[u8; 24], map: &'a KeyMap) -> Option<(&'a str, bool)> {
    let kind = u16::from_ne_bytes([buf[16], buf[17]]);
    let value = i32::from_ne_bytes(buf[20..24].try_into().unwrap());
    if kind != 1 || !matches!(value, 0 | 1) {
        return None;
    }
    let code = u16::from_ne_bytes([buf[18], buf[19]]);
    Some((map.get(&code)?.as_str(), value == 1))
}

pub fn listen(source: Source, tx: Sender<Event>) {
    thread::spawn(move || {
        if let Err(e) = source.read(&tx) {
            eprintln!("输入已断开 {e}");
        }
        let _ = tx.send(Event::Stop);
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invalid_keymaps_fail_closed() {
        for text in [
            "# empty", "bad A", "1 A\n1 B", "2 START", "3 A B", "65536 A",
        ] {
            assert!(parse_map(text).is_err(), "{text}");
        }
    }

    #[test]
    fn same_code_different_maps() {
        let a = parse_map("11 A # first\n12 LT").unwrap();
        let b = parse_map("11 MENU").unwrap();
        let mut event = [0; 24];
        event[16..18].copy_from_slice(&1u16.to_ne_bytes());
        event[18..20].copy_from_slice(&11u16.to_ne_bytes());
        event[20..].copy_from_slice(&1i32.to_ne_bytes());
        assert_eq!(decode(&event, &a), Some(("A", true)));
        assert_eq!(decode(&event, &b), Some(("MENU", true)));
        event[20..].copy_from_slice(&0i32.to_ne_bytes());
        assert_eq!(decode(&event, &b), Some(("MENU", false)));
        event[20..].copy_from_slice(&2i32.to_ne_bytes());
        assert_eq!(decode(&event, &b), None);
        event[20..].copy_from_slice(&1i32.to_ne_bytes());
        event[16..18].copy_from_slice(&3u16.to_ne_bytes());
        assert_eq!(decode(&event, &b), None);
    }
}
