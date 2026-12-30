//! 同一菜单的子进程持有 GIO 对象。此处只交换可见元数据和一次性选择，不接收命令。
use super::{Catalog, Event, Recipe};
use ab_core::directory::{AppDirectory, NativeEntry, Origin, RecipeLink, Selection};
use serde_json::{Value, json};
use std::{
    collections::BTreeSet,
    io::{self, BufRead, BufReader, Write},
    os::unix::net::UnixStream,
    sync::mpsc::{self, Sender},
};

pub fn gui<'a>(catalog: &'a Catalog, id: &str) -> Option<&'a Recipe> {
    let mut candidates = catalog
        .apps
        .iter()
        .chain(&catalog.descriptions)
        .filter(|p| p.kind == "gui" && p.matches.iter().any(|m| m == id));
    candidates.next().filter(|_| candidates.next().is_none())
}

fn association<'a>(catalog: &'a Catalog, row: &Value) -> Option<&'a Recipe> {
    let stem = row["id"].as_str()?.strip_suffix(".desktop")?;
    let exe = row["exe"].as_str()?;
    let recipe = if row["terminal"] == true {
        // 只有无附加参数的标准终端入口才与受管 foot 入口等价。
        if row["plain"] != true || stem != exe {
            return None;
        }
        catalog.terminal(exe)?
    } else {
        gui(catalog, stem)?
    };
    if let Some(l) = &recipe.launch
        && (l.argv.len() != 1 || l.argv[0] != exe)
    {
        return None;
    }
    Some(recipe)
}

#[derive(Default)]
struct Menu {
    directory: AppDirectory,
    selections: Vec<Selection>,
    generation: u64,
}

impl Menu {
    fn refresh(&mut self, catalog: &Catalog, rows: &[Value]) -> io::Result<Value> {
        self.generation += 1;
        self.selections.clear();
        let mut seen = BTreeSet::new();
        let mut conflicts = BTreeSet::new();
        let mut entries = Vec::new();
        for row in rows {
            let field = |key: &str| row[key].as_str().unwrap_or_default().to_owned();
            let link = association(catalog, row).map(RecipeLink::from);
            if let Some(link) = &link
                && !seen.insert(link.id.clone())
            {
                conflicts.insert(link.id.clone());
            }
            entries.push(NativeEntry {
                source: field("source"),
                id: field("id"),
                name: field("title"),
                capabilities: ["launch".into()].into(),
                icon: None,
                recipe: link,
            });
        }
        for entry in &mut entries {
            if entry
                .recipe
                .as_ref()
                .is_some_and(|r| conflicts.contains(&r.id))
            {
                entry.recipe = None;
            }
        }
        self.directory
            .replace_node(
                "local",
                catalog,
                entries,
                catalog.apps.iter().map(|p| p.id.as_str()),
            )
            .map_err(io::Error::other)?;
        let mut native = json!({});
        let mut standalone = Vec::new();
        for (key, entry) in self.directory.entries() {
            if key.origin == Origin::Recipe {
                standalone.push(&key.id);
                continue;
            }
            let recipe = entry.recipe(catalog);
            let token = format!("{}-{}", self.generation, self.selections.len());
            self.selections.push(self.directory.select(key).unwrap());
            native[&key.id] = json!({"token":token, "recipe":recipe.map(|p| &p.id),
                "managed":recipe.is_some_and(|p|p.kind!="gui" && p.launch.is_some())});
        }
        Ok(json!({"native":native, "standalone":standalone}))
    }

    fn valid(&self, token: &str) -> bool {
        let Some((generation, index)) = token.split_once('-') else {
            return false;
        };
        generation == self.generation.to_string()
            && index
                .parse::<usize>()
                .ok()
                .and_then(|i| self.selections.get(i))
                .and_then(|selection| self.directory.resolve(selection))
                .is_some()
    }
}

/// 与逻辑键管道分离。大目录交换不占用输入线程，旧启动器仍能只写一行选择。
pub fn serve(
    socket: UnixStream,
    catalog: &Catalog,
    epoch: u64,
    tx: &Sender<Event>,
) -> io::Result<String> {
    let mut menu = Menu::default();
    let mut stream = BufReader::new(socket);
    loop {
        let mut line = String::new();
        stream.read_line(&mut line)?;
        if let Some(data) = line.strip_prefix("directory:") {
            let rows: Vec<Value> = serde_json::from_str(data)?;
            writeln!(stream.get_mut(), "{}", menu.refresh(catalog, &rows)?)?;
        } else if let Some(token) = line.trim().strip_prefix("activate:") {
            let (reply, result) = mpsc::channel();
            let allowed = menu.valid(token)
                && tx.send(Event::Activate(epoch, reply)).is_ok()
                && result.recv().unwrap_or(false);
            writeln!(stream.get_mut(), "{allowed}")?;
        } else {
            return Ok(line);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn native_and_managed() {
        let catalog = Catalog::scan(Path::new("session/recipes")).unwrap();
        let mut menu = Menu::default();
        let mut rows = vec![
            json!({"source":"system","id":"thunar.desktop","exe":"thunar","title":"文件"}),
            json!({"source":"user","id":"other.desktop","exe":"thunar","title":"文件"}),
            json!({"source":"user","id":"vim.desktop","exe":"vim","title":"Vim","terminal":true,"plain":true}),
        ];
        let result = menu.refresh(&catalog, &rows).unwrap();
        assert_eq!(result["native"]["thunar.desktop"]["recipe"], "files");
        assert!(result["native"]["other.desktop"]["recipe"].is_null());
        assert_eq!(result["native"]["vim.desktop"]["managed"], true);
        let standalone = result["standalone"].as_array().unwrap();
        assert!(standalone.contains(&json!("compressor")));
        assert!(!standalone.contains(&json!("files")));
        let token = result["native"]["thunar.desktop"]["token"]
            .as_str()
            .unwrap();
        assert!(menu.valid(token));
        rows[0]["exe"] = json!("another");
        rows[2]["plain"] = json!(false);
        let changed = menu.refresh(&catalog, &rows).unwrap();
        assert!(!menu.valid(token));
        assert!(changed["native"]["thunar.desktop"]["recipe"].is_null());
        assert!(changed["native"]["vim.desktop"]["recipe"].is_null());
        rows[0]["exe"] = json!("thunar");
        rows[1]["id"] = json!("org.xfce.Thunar.desktop");
        let ambiguous = menu.refresh(&catalog, &rows).unwrap();
        assert!(ambiguous["native"]["thunar.desktop"]["recipe"].is_null());
        assert!(ambiguous["native"]["org.xfce.Thunar.desktop"]["recipe"].is_null());
    }
}
