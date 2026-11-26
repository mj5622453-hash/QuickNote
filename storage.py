"""按日存储 Markdown 摘录，SQLite 用于检索新旧笔记。"""
import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path
from threading import Lock
from uuid import uuid4

from config import app_dir
from knowledge import topics_for_note

DB_PATH = os.path.join(app_dir(), "notes.db")
_KNOWLEDGE_SOURCE = "COALESCE(NULLIF(TRIM(proc), ''), '未知来源')"
_MUTATION_LOCK = Lock()
_MARKER_PREFIX = "<!-- quicknote "
_MARKER_SUFFIX = " -->"
_NOTE_HEADING = re.compile(r"## \d{2}:\d{2}(?: · .*)?")
_DAILY_FILE = re.compile(r"随手笔记-\d{4}-\d{2}-\d{2}\.md")
_UID = re.compile(r"[0-9a-f]{32}")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _MUTATION_LOCK, closing(_conn()) as c, c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                text TEXT NOT NULL,
                proc TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                file TEXT NOT NULL DEFAULT '',
                note_uid TEXT
            )"""
        )
        columns = {row["name"] for row in c.execute("PRAGMA table_info(notes)")}
        if "note_uid" not in columns:
            c.execute("ALTER TABLE notes ADD COLUMN note_uid TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS idx_notes_ts ON notes(ts)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_notes_uid ON notes(note_uid)")


def md_path_for(save_dir: str, date_str: str) -> str:
    return os.path.join(save_dir, f"随手笔记-{date_str}.md")


def _entry_heading(dt: datetime, proc: str, title: str) -> str:
    source = " · ".join(value for value in (proc, title) if value)
    heading = f"## {dt:%H:%M}"
    return f"{heading} · {source}" if source else heading


def format_entry(dt: datetime, proc: str, title: str, text: str) -> str:
    """保留旧版 Markdown 摘录块的格式。"""
    quote = "\n".join(("> " + line).rstrip() for line in text.splitlines()) or "> "
    return f"{_entry_heading(dt, proc, title)}\n{quote}"


def _read_md(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None


def _replace_md(path: Path, previous: str | None, content: str) -> None:
    """避免直接截断文件，并在替换前检查文件是否被其他编辑器修改。"""
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if _read_md(path) != previous:
            raise OSError("笔记文件已被修改，请重试")
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _insert_into_md(path: Path, date_str: str, entry: str) -> None:
    previous = _read_md(path)
    if previous is None:
        content = f"# 随手笔记 · {date_str}\n\n{entry}\n"
    else:
        newline = "\r\n" if "\r\n" in previous else "\n"
        entry = entry.replace("\n", newline)
        lines = previous.splitlines(keepends=True)
        index = next((index for index, line in enumerate(lines) if line.startswith("## ")), len(lines))
        if index == len(lines):
            prefix = previous.rstrip("\r\n")
            content = f"{prefix}{newline}{newline}{entry}{newline}"
        else:
            content = "".join(lines[:index]) + entry + newline * 2 + "".join(lines[index:])
    _replace_md(path, previous, content)


def _make_entry(dt: datetime, note: dict) -> str:
    proc = " ".join(note["proc"].splitlines())
    title = " ".join(note["title"].splitlines())
    heading = _entry_heading(dt, proc, title)
    metadata = json.dumps(
        [note["note_uid"], note["ts"], note["proc"], note["title"]],
        ensure_ascii=True,
        separators=(",", ":"),
    ).replace("--", r"\u002d\u002d")
    quote = "\n".join("> " + line if line else ">" for line in note["text"].split("\n"))
    return f"{heading}\n{_MARKER_PREFIX}{metadata}{_MARKER_SUFFIX}\n{quote}"


def _note_blocks(lines: list[str]):
    """识别笔记标题、可选的标识与紧随其后的引用，保留用户另写的段落。"""
    for start, line in enumerate(lines):
        heading = line.rstrip("\r\n")
        if not _NOTE_HEADING.fullmatch(heading):
            continue
        end = start + 1
        metadata = None
        if end < len(lines) and lines[end].startswith(_MARKER_PREFIX):
            marker = lines[end].rstrip("\r\n")
            raw = marker[len(_MARKER_PREFIX):-len(_MARKER_SUFFIX)]
            try:
                metadata = json.loads(raw)
                if not marker.endswith(_MARKER_SUFFIX) or not isinstance(metadata, list) or len(metadata) != 4:
                    raise ValueError
                uid, ts, proc, title = metadata
                if not all(isinstance(value, str) for value in metadata) or not _UID.fullmatch(uid):
                    raise ValueError
                datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
            except ValueError as error:
                raise ValueError(f"无法读取 Markdown 第 {end + 1} 行的摘录标识") from error
            end += 1
        quote = []
        while end < len(lines):
            text = lines[end].rstrip("\r\n")
            if text == ">":
                quote.append("")
            elif text.startswith("> "):
                quote.append(text[2:])
            else:
                break
            end += 1
        if quote:
            yield start, end, heading, metadata, "\n".join(quote)
        elif metadata:
            raise ValueError(f"Markdown 第 {start + 1} 行的摘录缺少正文")


def _index_note(c: sqlite3.Connection, note: dict) -> int:
    cursor = c.execute(
        "INSERT INTO notes(ts, text, proc, title, file, note_uid) VALUES(?,?,?,?,?,?)",
        (note["ts"], note["text"], note["proc"], note["title"], note["file"], note["note_uid"]),
    )
    return cursor.lastrowid


def append_note(text: str, proc: str, title: str, save_dir: str,
                max_len: int = 5000, dt: datetime = None) -> dict:
    """写入 Markdown 后更新索引。索引失败时保留可恢复的正文。"""
    dt = dt or datetime.now()
    text = "\n".join((text or "").strip().splitlines())
    if len(text) > max_len:
        text = text[:max_len] + " ……[已截断]"
    if not text:
        raise ValueError("empty text")
    if not save_dir:
        raise ValueError("未设置保存目录")
    date_str = f"{dt:%Y-%m-%d}"
    path = Path(os.path.abspath(md_path_for(save_dir, date_str)))
    note = {"id": None, "ts": f"{dt:%Y-%m-%d %H:%M:%S}", "text": text,
            "proc": proc, "title": title, "file": str(path), "note_uid": uuid4().hex,
            "index_pending": True}
    with _MUTATION_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        _insert_into_md(path, date_str, _make_entry(dt, note))
        try:
            with closing(_conn()) as c, c:
                note_id = _index_note(c, note)
        except sqlite3.Error:
            return note
    note["id"] = note_id
    note["index_pending"] = False
    return note


def repair_index(save_dir: str) -> int:
    """按当前目录的 Markdown 修复有标识的索引，返回新增条数。"""
    if not save_dir:
        return 0
    folder = Path(os.path.abspath(save_dir))
    if not folder.exists():
        return 0
    indexed_paths = {}
    recovered = {}
    added = 0
    with _MUTATION_LOCK, closing(_conn()) as c, c:
        for path in sorted(folder.iterdir()):
            if not _DAILY_FILE.fullmatch(path.name) or not path.is_file():
                continue
            content = _read_md(path)
            if content is None:
                continue
            unmarked = set()
            indexed_paths[os.path.normcase(str(path))] = unmarked
            for _, _, heading, metadata, text in reversed(list(_note_blocks(content.splitlines(keepends=True)))):
                if metadata is None:
                    unmarked.add((heading, text))
                    continue
                uid, ts, proc, title = metadata
                if uid in recovered:
                    raise ValueError(f"笔记文件含重复摘录标识：{path.name}")
                recovered[uid] = {"ts": ts, "text": text, "proc": proc, "title": title,
                                  "file": str(path), "note_uid": uid}

        existing = {
            row["note_uid"]: row
            for row in c.execute("SELECT * FROM notes WHERE note_uid IS NOT NULL")
        }
        for uid, note in recovered.items():
            current = existing.get(uid)
            if current is None:
                _index_note(c, note)
                added += 1
            elif os.path.normcase(current["file"]) != os.path.normcase(note["file"]):
                raise ValueError("同一摘录标识出现在不同的笔记文件")
            elif current["text"] != note["text"]:
                c.execute("UPDATE notes SET text=? WHERE note_uid=?", (note["text"], uid))

        for uid, row in existing.items():
            unmarked = indexed_paths.get(os.path.normcase(row["file"]))
            if unmarked is not None and uid not in recovered and _legacy_key(row) not in unmarked:
                c.execute("DELETE FROM notes WHERE id=?", (row["id"],))
    return added


def count_today(dt: datetime = None) -> int:
    dt = dt or datetime.now()
    with closing(_conn()) as c:
        row = c.execute(
            "SELECT COUNT(*) AS n FROM notes WHERE ts LIKE ?",
            (f"{dt:%Y-%m-%d}%",),
        ).fetchone()
    return int(row["n"])


def recent_notes(limit: int = 200):
    with closing(_conn()) as c:
        rows = c.execute(
            "SELECT * FROM notes ORDER BY ts DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(row) for row in rows]


def search_notes(keyword: str, limit: int = 200):
    kw = f"%{keyword.strip()}%"
    with closing(_conn()) as c:
        rows = c.execute(
            "SELECT * FROM notes WHERE text LIKE ? OR title LIKE ? OR proc LIKE ? "
            "ORDER BY ts DESC, id DESC LIMIT ?",
            (kw, kw, kw, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def _distribution(counts: Counter) -> list[dict]:
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0].casefold(), pair[0]))
    return [{"value": label, "count": count} for label, count in ordered]


def knowledge_summary(now: datetime | None = None) -> dict:
    """统计所有已索引的摘录。近七天包括今天及此前六个自然日。"""
    today = (now or datetime.now()).date()
    today_key = today.isoformat()
    week_start = (today - timedelta(days=6)).isoformat()
    days = Counter()
    sources = Counter()
    topics = Counter()

    with closing(_conn()) as c:
        rows = c.execute(f"SELECT ts, title, text, {_KNOWLEDGE_SOURCE} AS source FROM notes")
        for row in rows:
            days[row["ts"][:10]] += 1
            sources[row["source"]] += 1
            topics.update(topics_for_note(row["title"], row["text"]))

    return {
        "today": days[today_key],
        "last_7_days": sum(count for day, count in days.items() if week_start <= day <= today_key),
        "total": sum(days.values()),
        "active_days": len(days),
        "sources": _distribution(sources),
        "days": [{"value": day, "count": days[day]} for day in sorted(days, reverse=True)],
        "topics": _distribution(topics),
    }


def knowledge_notes(kind: str, value: str, limit: int = 200, offset: int = 0,
                    keyword: str = "") -> list[dict]:
    """按日期、来源或主题检索，可在组内搜索并分页。"""
    group_filter = {
        "day": "substr(ts, 1, 10) = :value",
        "source": f"{_KNOWLEDGE_SOURCE} = :value",
        "topic": "1 = 1",
    }.get(kind)
    if group_filter is None:
        raise ValueError(f"未知知识库分组：{kind}")
    if limit < 0 or offset < 0:
        raise ValueError("分页参数不能为负数")
    if limit == 0:
        return []

    keyword = keyword.strip()
    query = f"SELECT * FROM notes WHERE {group_filter}"
    if keyword:
        query += (
            " AND (instr(lower(title), lower(:keyword)) > 0 "
            f"OR instr(lower({_KNOWLEDGE_SOURCE}), lower(:keyword)) > 0 "
            "OR instr(lower(text), lower(:keyword)) > 0)"
        )
    query += " ORDER BY ts DESC, id DESC"
    params = {"value": value, "keyword": keyword, "limit": limit, "offset": offset}
    if kind != "topic":
        query += " LIMIT :limit OFFSET :offset"

    with closing(_conn()) as c:
        rows = c.execute(query, params)
        if kind == "topic":
            matches = (row for row in rows if value in topics_for_note(row["title"], row["text"]))
            return [dict(row) for row in islice(matches, offset, offset + limit)]
        return [dict(row) for row in rows]


def get_note(note_id: int):
    with closing(_conn()) as c:
        row = c.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
    return dict(row) if row else None


def _legacy_key(note) -> tuple[str, str]:
    heading = _entry_heading(datetime.fromisoformat(note["ts"]), note["proc"], note["title"])
    text = "\n".join(line.rstrip() for line in note["text"].splitlines())
    return heading, text


def _matching_span(lines: list[str], note: dict) -> tuple[int, int] | None:
    heading, expected = _legacy_key(note)
    uid = note["note_uid"]
    matches = []
    for start, end, block_heading, metadata, quote in _note_blocks(lines):
        if uid:
            if metadata and metadata[0] == uid:
                matches.append((start, end, quote == note["text"]))
        elif metadata is None and block_heading == heading and quote == expected:
            matches.append((start, end, True))
    if len(matches) == 1 and matches[0][2]:
        return matches[0][:2]
    return None


def delete_note(note_id: int) -> bool:
    """仅删除唯一、内容仍匹配的 Markdown 摘录块。"""
    with _MUTATION_LOCK:
        note = get_note(note_id)
        if not note or not note["file"]:
            return False
        path = Path(note["file"])
        previous = _read_md(path)
        if previous is None:
            return False
        lines = previous.splitlines(keepends=True)
        span = _matching_span(lines, note)
        if span is None:
            return False
        start, end = span
        content = "".join(lines[:start] + lines[end:])
        replaced = False
        try:
            with closing(_conn()) as c, c:
                if not note["note_uid"]:
                    candidates = c.execute(
                        "SELECT * FROM notes WHERE note_uid IS NULL AND substr(ts,1,16)=?",
                        (note["ts"][:16],),
                    )
                    file_key = os.path.normcase(os.path.abspath(path))
                    expected = _legacy_key(note)
                    if any(
                        row["id"] != note_id and row["file"]
                        and os.path.normcase(os.path.abspath(row["file"])) == file_key
                        and _legacy_key(row) == expected
                        for row in candidates
                    ):
                        return False
                deleted = c.execute("DELETE FROM notes WHERE id=?", (note_id,))
                if not deleted.rowcount:
                    return False
                _replace_md(path, previous, content)
                replaced = True
        except sqlite3.Error:
            if replaced:
                _replace_md(path, content, previous)
            raise
    return True
