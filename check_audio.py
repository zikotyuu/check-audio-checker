#!/usr/bin/env python3
"""
音声ファイル破損チェックツール

フォルダ内の音声ファイルを ffmpeg で最後までデコードし、壊れているファイルを見つけます。

使い方（どれでもOK）:
  ・黒い画面（このソフトの画面）に、チェックしたいフォルダを直接ドラッグ&ドロップして Enter
    （終わったら続けて次のフォルダをドロップできます。何も入力せず Enter で終了）
  ・check_audio.exe（またはこの .py）のアイコンにフォルダをドロップ（複数フォルダ可）
  ・コマンドラインから: python check_audio.py D:\\Music -j 2
  ・過去に作った CSV（見にくい形式）をドロップすると、新しい3列の形式に変換します

結果:
  ・画面にリアルタイムで進捗（今どのフォルダのどのファイルか）を表示
  ・エラーが出たファイルだけを CSV に記録（このソフトと同じフォルダに作成）
      フォルダ（検索フォルダからの相対パス） | ファイル名 | 判定（警告 または NG）
      ※ 直前の行と同じフォルダなら、フォルダ欄は空になります
  ・エラーがなければ CSV は作りません
  ・エラーメッセージの詳細は画面にだけ表示し、CSV には書きません

判定（CSV に残るのは 警告 と NG のみ）:
  警告 : デコードはできたが軽微なエラーが出た（一部欠損の可能性）
  NG   : 読み込み失敗・0バイト・デコードエラー・フォルダが読めない

ffmpeg は、このソフトと同じフォルダにあればそれを、なければ PATH から探します。
"""

import argparse
import csv
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

AUDIO_EXTS = {
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus",
    ".wma", ".aif", ".aiff", ".ape", ".wv", ".mka", ".amr", ".mp2",
}

TIMEOUT_SEC = 600      # 1ファイルあたりの最大待ち時間
ROOT_LABEL = "(直下)"  # 検索フォルダ直下のファイルのフォルダ表記
FFMPEG = "ffmpeg"


# ---------------------------------------------------------------- 画面表示
def _w(ch):
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def disp_width(s):
    return sum(_w(c) for c in s)


def fit(s, width):
    """表示幅に収まるよう、長い場合は先頭を省略して末尾（ファイル名側）を残す"""
    if disp_width(s) <= width:
        return s
    out, w = [], 3
    for c in reversed(s):
        if w + _w(c) > width:
            break
        out.append(c)
        w += _w(c)
    return "..." + "".join(reversed(out))


def term_cols():
    return max(40, shutil.get_terminal_size((100, 20)).columns - 1)


def status_line(text):
    """同じ行を上書きして進捗を表示"""
    cols = term_cols()
    line = fit(text, cols)
    sys.stdout.write("\r" + line + " " * (cols - disp_width(line)))
    sys.stdout.flush()


def println(text=""):
    """進捗行を消してから普通に1行出力"""
    sys.stdout.write("\r" + " " * term_cols() + "\r")
    print(text)
    sys.stdout.flush()


# ---------------------------------------------------------------- 検査
def app_dir():
    """このソフト（exe または .py）が置かれているフォルダ"""
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def find_ffmpeg():
    """同じフォルダの ffmpeg を優先し、なければ PATH から探す"""
    base = app_dir()
    for name in ("ffmpeg.exe", "ffmpeg"):
        local = base / name
        if local.is_file():
            return str(local)
    return shutil.which("ffmpeg")


def check_file(path):
    """1ファイルを検査して (状態, 詳細) を返す"""
    try:
        size = path.stat().st_size
    except OSError as e:
        return "NG", f"ファイル情報を取得できません: {e}"

    if size == 0:
        return "NG", "0バイトのファイル"

    cmd = [FFMPEG, "-v", "error", "-i", str(path), "-vn", "-f", "null", "-"]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        return "NG", f"{TIMEOUT_SEC}秒でタイムアウト（ディスク読み取り不良の可能性）"
    except OSError as e:
        return "NG", f"実行エラー: {e}"

    err = " / ".join(line.strip() for line in r.stderr.splitlines() if line.strip())
    if r.returncode != 0:
        return "NG", err or f"ffmpeg 終了コード {r.returncode}"
    if err:
        # データ破損を示すエラーは NG、それ以外の軽微な警告は 警告
        if "Decoding error" in err or "decode_frame() failed" in err:
            return "NG", err[:300]
        return "警告", err[:300]
    return "OK", ""


# ---------------------------------------------------------------- ファイル収集
def folder_label(root, folder, multi):
    """検索フォルダより下のサブフォルダ名（検索フォルダ自体は含めない）"""
    rel = os.path.relpath(folder, root)
    rel = ROOT_LABEL if rel == "." else rel
    if multi:  # 複数フォルダの場合は、どの検索フォルダか分かるよう先頭に付ける
        rel = root.name + (os.sep + rel if rel != ROOT_LABEL else "")
    return rel


def collect(roots):
    """(並び替えキー, フォルダ表記, ファイル名, パス) のリストと、読めなかったフォルダの一覧を返す"""
    entries, errors = [], []
    multi = len(roots) > 1
    count = 0
    for ri, root in enumerate(roots):
        def on_error(e, root=root):
            errors.append((folder_label(root, e.filename or root, multi), str(e)))

        for dirpath, dirnames, filenames in os.walk(root, onerror=on_error):
            dirnames.sort()
            label = folder_label(root, dirpath, multi)
            rel_parts = Path(os.path.relpath(dirpath, root)).parts
            rel_parts = () if rel_parts == (".",) else rel_parts
            for fn in filenames:
                if os.path.splitext(fn)[1].lower() in AUDIO_EXTS:
                    key = (ri, tuple(p.lower() for p in rel_parts), fn.lower())
                    entries.append((key, label, fn, Path(dirpath) / fn))
                    count += 1
            status_line(f"フォルダを検索中... {count}件  {label}")
    entries.sort(key=lambda e: e[0])
    return entries, errors


# ---------------------------------------------------------------- 入力
def parse_paths(line):
    """黒い画面にドロップされた文字列からフォルダのパスを取り出す
    （"..." や '...' 、PowerShell の & '...' 形式、複数同時ドロップに対応）"""
    line = line.strip()
    if line.startswith("& "):
        line = line[2:].strip()
    whole = line.strip("\"'")
    if whole and os.path.isdir(whole):  # 引用符なしでスペースを含むパスもここで拾う
        return [whole]
    found = re.findall(r'"([^"]*)"|\'([^\']*)\'|(\S+)', line)
    return [a or b or c for a, b, c in found]


def to_roots(paths):
    roots = []
    for p in paths:
        rp = Path(p)
        if rp.is_dir():
            roots.append(rp.resolve())
        else:
            println(f"スキップ（フォルダではありません）: {p}")
    return roots


# ---------------------------------------------------------------- 記録（エラーのみ）
class Report:
    """エラー（警告・NG）が出たファイルだけを CSV に記録する。最初のエラーが出た時に作成。"""

    def __init__(self):
        self.f = None
        self.w = None
        self.path = None
        self.prev = None

    def _open_new(self, base, stamp):
        """既存ファイルを上書きしないよう、同名があれば連番を付けて新規作成"""
        n = 0
        while True:
            name = f"audio_check_{stamp}" + (f"_{n}" if n else "") + ".csv"
            path = base / name
            try:
                self.f = path.open("x", newline="", encoding="utf-8-sig")
                return path
            except FileExistsError:
                n += 1

    def add(self, folder, fname, status, detail):
        if self.f is None:
            stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
            try:
                self.path = self._open_new(app_dir(), stamp)
            except OSError:
                self.path = self._open_new(Path.cwd(), stamp)  # ソフトのフォルダに書き込めない場合
            self.w = csv.writer(self.f)
            self.w.writerow(["フォルダ", "ファイル名", "判定"])
        # 同じフォルダが続く間は、フォルダ欄を空にして記録（詳細は CSV に書かない）
        self.w.writerow([folder if folder != self.prev else "", fname, status])
        self.f.flush()
        self.prev = folder

    def close(self):
        if self.f:
            self.f.close()


# ---------------------------------------------------------------- 過去の CSV を新形式に変換
def _read_csv_rows(path):
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    return list(csv.reader(text.splitlines()))


def _unique_path(base):
    n = 0
    while True:
        p = base.with_name(base.stem + (f"_{n}" if n else "") + base.suffix)
        if not p.exists():
            return p
        n += 1


def convert_csv(src):
    """過去に作った CSV（4列・3列・旧形式）を、フォルダ｜ファイル名｜判定 の形式に変換する"""
    try:
        rows = _read_csv_rows(src)
    except OSError as e:
        println(f"読み込めません: {src}  ({e})")
        return False
    if not rows:
        println(f"空のファイルです: {src}")
        return False

    head = [c.strip() for c in rows[0]]
    body = rows[1:]
    if "判定" not in head:
        println(f"形式が分からないため変換できません（見出しに「判定」がありません）: {src.name}")
        return False
    ji = head.index("判定")
    items = []  # (フォルダ, ファイル名, 判定)

    if "フォルダ" in head and "ファイル名" in head:
        # 新旧どちらの「フォルダ｜ファイル名｜判定｜…」形式。空のフォルダ欄は直前のフォルダとみなす
        fi, ni = head.index("フォルダ"), head.index("ファイル名")
        cur = ""
        for r in body:
            if len(r) <= max(fi, ni, ji):
                continue
            if r[fi].strip():
                cur = r[fi].strip()
            items.append((cur, r[ni].strip(), r[ji].strip()))
    elif "ファイル" in head:
        # 最初の版：「判定｜ファイル（フルパス）｜詳細」形式
        pi = head.index("ファイル")
        full = []
        for r in body:
            if len(r) <= max(pi, ji):
                continue
            d, _, n = r[pi].strip().replace("\\", "/").rpartition("/")
            full.append((d, n, r[ji].strip()))
        try:
            common = posixpath.commonpath([d for d, _, _ in full if d]) if full else ""
        except ValueError:
            common = ""
        for d, n, st in full:
            rel = posixpath.relpath(d, common) if (d and common) else (d or ".")
            rel = ROOT_LABEL if rel == "." else rel.replace("/", os.sep)
            items.append((rel, n, st))
        items.sort(key=lambda x: (x[0].lower(), x[1].lower()))
    else:
        println(f"形式が分からないため変換できません: {src.name}")
        return False

    items = [it for it in items if it[2] in ("警告", "NG")]
    dest = _unique_path(src.with_name(src.stem + "_変換後.csv"))
    prev = None
    with dest.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["フォルダ", "ファイル名", "判定"])
        for folder, fname, st in items:
            w.writerow([folder if folder != prev else "", fname, st])
            prev = folder
    print(f"変換しました: {src.name} → {dest.name}（エラー {len(items)} 件）")
    print(f"  保存先: {dest}")
    return True


# ---------------------------------------------------------------- 検査の実行
def run_check(roots, jobs):
    t0 = time.time()
    for r in roots:
        print(f"検索フォルダ: {r}")
    entries, walk_errors = collect(roots)
    total = len(entries)
    println(f"{total} 件の音声ファイルを検査します。\n")

    report = Report()
    counts = {"OK": 0, "警告": 0, "NG": 0}
    problems = []
    interrupted = False

    ex = ThreadPoolExecutor(max_workers=max(1, jobs))
    futures = [ex.submit(check_file, e[3]) for e in entries]
    shown_folder = None
    try:
        for i, (_, folder, fname, _path) in enumerate(entries, 1):
            if folder != shown_folder:
                println(f"▶ {folder}")
                shown_folder = folder
            status_line(f"  [{i}/{total}  {i * 100 // total}%] {fname}")
            status, detail = futures[i - 1].result()
            counts[status] += 1
            if status != "OK":
                println(f"  [{status}] {folder}{os.sep}{fname}\n         {detail}")
                problems.append((status, f"{folder}{os.sep}{fname}"))
                report.add(folder, fname, status, detail)

        # 読み取れなかったフォルダも NG として記録
        for folder, msg in walk_errors:
            counts["NG"] += 1
            problems.append(("NG", f"{folder}{os.sep}(フォルダを読み取れません)"))
            println(f"  [NG] {folder}  フォルダを読み取れません: {msg}")
            report.add(folder, "(フォルダを読み取れません)", "NG", msg)
    except KeyboardInterrupt:
        interrupted = True
        ex.shutdown(wait=False, cancel_futures=True)
    else:
        ex.shutdown()
    report.close()

    println()
    print("===== " + ("中断しました（ここまでの結果）" if interrupted else "結果") + " =====")
    print(f"OK   : {counts['OK']}")
    print(f"警告 : {counts['警告']}")
    print(f"NG   : {counts['NG']}")
    if problems:
        print("\nエラーが出たファイル:")
        for status, line in problems[:30]:
            print(f"  [{status}] {line}")
        if len(problems) > 30:
            print(f"  ...ほか {len(problems) - 30} 件（CSV を確認してください）")
        print(f"\nレポート（エラーのみ記録）: {report.path}")
    elif not interrupted:
        print("\nエラーは見つかりませんでした。（CSV は作成していません）")
    print(f"所要時間: {int(time.time() - t0)} 秒")


# ---------------------------------------------------------------- メイン
def pause_if_needed(enabled):
    """exe のアイコンへのドロップ起動時、ウィンドウがすぐ閉じないようにする"""
    if enabled:
        try:
            input("\nEnterキーで終了します...")
        except EOFError:
            pass


def process_inputs(paths, jobs):
    """フォルダは検査、CSV ファイルは新形式に変換。何か処理したら True"""
    csvs = [p for p in paths if Path(p).is_file() and p.lower().endswith(".csv")]
    others = [p for p in paths if p not in csvs]
    done = False
    for c in csvs:
        done = convert_csv(Path(c)) or done
    roots = to_roots(others) if others else []
    if roots:
        run_check(roots, jobs)
        done = True
    return done


def main():
    global FFMPEG
    ap = argparse.ArgumentParser(description="音声ファイル破損チェック")
    ap.add_argument("folders", nargs="*", help="チェックするフォルダ（複数可）")
    ap.add_argument("-j", "--jobs", type=int, default=4, help="同時処理数 (既定: 4)")
    ap.add_argument("--no-pause", action="store_true", help="終了時に Enter 待ちをしない")
    args = ap.parse_args()

    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        print("エラー: ffmpeg が見つかりません。")
        print("ffmpeg.exe をこのプログラムと同じフォルダに置くか、PATH を通してください。")
        pause_if_needed(not args.no_pause)
        sys.exit(1)
    FFMPEG = ffmpeg

    # アイコン／引数でフォルダを渡された場合：1回検査して終了
    if args.folders:
        ok = process_inputs(args.folders, args.jobs)
        if not ok:
            print("チェックするフォルダがありません。")
        pause_if_needed(getattr(sys, "frozen", False) and not args.no_pause)
        if not ok:
            sys.exit(1)
        return

    # 黒い画面にフォルダをドロップする方式：繰り返し検査できる
    print("=" * 60)
    print(" 音声ファイル破損チェック")
    print("=" * 60)
    while True:
        print("\nチェックしたいフォルダをこの画面にドラッグ&ドロップして、")
        print("Enterキーを押してください。（何も入力せず Enter で終了）")
        print("※ 過去に作った CSV をドロップすると、新しい形式に変換します")
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            break
        if not line.strip():
            break
        print()
        if not process_inputs(parse_paths(line), args.jobs):
            print("フォルダが見つかりませんでした。もう一度ドロップしてください。")


if __name__ == "__main__":
    main()
