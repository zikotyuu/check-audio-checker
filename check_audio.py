#!/usr/bin/env python3
"""
音声ファイル破損チェックツール

フォルダ内の音声ファイルを ffmpeg で最後まで実際にデコードし、
壊れているファイルを見つけます。

使い方:
  ・check_audio.exe（またはこの .py）に、チェックしたいフォルダをドラッグ&ドロップ
    （複数フォルダを同時にドロップしてもOK）
  ・ダブルクリックするとフォルダ選択ダイアログが開きます
  ・コマンドラインから: python check_audio.py D:\\Music -j 2

結果:
  ・画面にリアルタイムで進捗（今どのフォルダのどのファイルか）を表示
  ・CSV を、このソフトと同じフォルダに作成（1件ごとに書き込むので、途中で止めても残ります）
      フォルダ（検索フォルダからの相対パス） | ファイル名 | 判定 | 詳細
      ※ 直前の行と同じフォルダなら、フォルダ欄は空になります

判定:
  OK   : 最後まで問題なくデコードできた
  警告 : デコードはできたが軽微なエラーが出た（一部欠損の可能性）
  NG   : 読み込み失敗・0バイト・デコードエラー・フォルダが読めない

ffmpeg は、このソフトと同じフォルダにあればそれを、なければ PATH から探します。
"""

import argparse
import csv
import os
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
    if multi:  # 複数フォルダをドロップした場合は、どの検索フォルダか分かるよう先頭に付ける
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
def pick_folder():
    try:
        import tkinter as tk
        from tkinter import filedialog
        tk.Tk().withdraw()
        return filedialog.askdirectory(title="チェックするフォルダを選択")
    except Exception:
        return input("チェックするフォルダのパスを入力: ").strip().strip('"')


def pause_if_needed(enabled):
    """exe のダブルクリック／ドロップ起動時、ウィンドウがすぐ閉じないようにする"""
    if enabled:
        try:
            input("\nEnterキーで終了します...")
        except EOFError:
            pass


# ---------------------------------------------------------------- メイン
def main():
    global FFMPEG
    ap = argparse.ArgumentParser(description="音声ファイル破損チェック")
    ap.add_argument("folders", nargs="*", help="チェックするフォルダ（複数可・ドロップ可）")
    ap.add_argument("-j", "--jobs", type=int, default=4, help="同時処理数 (既定: 4)")
    ap.add_argument("--no-pause", action="store_true", help="終了時に Enter 待ちをしない")
    args = ap.parse_args()
    pause = (getattr(sys, "frozen", False) or not args.folders) and not args.no_pause

    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        print("エラー: ffmpeg が見つかりません。")
        print("ffmpeg.exe をこのプログラムと同じフォルダに置くか、PATH を通してください。")
        pause_if_needed(pause)
        sys.exit(1)
    FFMPEG = ffmpeg

    paths = args.folders
    if not paths:
        picked = pick_folder()
        paths = [picked] if picked else []

    roots = []
    for p in paths:
        rp = Path(p)
        if rp.is_dir():
            roots.append(rp.resolve())
        else:
            print(f"スキップ（フォルダではありません）: {p}")
    if not roots:
        print("チェックするフォルダがありません。")
        pause_if_needed(pause)
        sys.exit(1)
    multi = len(roots) > 1

    t0 = time.time()
    for r in roots:
        print(f"検索フォルダ: {r}")
    entries, walk_errors = collect(roots)
    total = len(entries)
    println(f"{total} 件の音声ファイルを検査します。\n")

    name = f"audio_check_{datetime.now():%Y%m%d_%H%M%S}.csv"
    report = app_dir() / name
    try:
        out = report.open("w", newline="", encoding="utf-8-sig")
    except OSError:
        report = Path.cwd() / name  # ソフトのフォルダに書き込めない場合
        out = report.open("w", newline="", encoding="utf-8-sig")

    counts = {"OK": 0, "警告": 0, "NG": 0}
    ng_list = []
    interrupted = False

    with out:
        w = csv.writer(out)
        w.writerow(["フォルダ", "ファイル名", "判定", "詳細"])
        out.flush()

        ex = ThreadPoolExecutor(max_workers=max(1, args.jobs))
        futures = [ex.submit(check_file, e[3]) for e in entries]
        prev_folder = None
        try:
            for i, (_, folder, fname, _path) in enumerate(entries, 1):
                if folder != prev_folder:
                    println(f"▶ {folder}")
                status_line(f"  [{i}/{total}  {i * 100 // total}%] {fname}")
                status, detail = futures[i - 1].result()
                counts[status] += 1
                if status != "OK":
                    println(f"  [{status}] {folder}{os.sep}{fname}\n         {detail}")
                    if status == "NG":
                        ng_list.append(f"{folder}{os.sep}{fname}")
                # 同じフォルダが続く間は、フォルダ欄を空にして記録
                w.writerow([folder if folder != prev_folder else "", fname, status, detail])
                out.flush()
                prev_folder = folder

            # 読み取れなかったフォルダも NG として記録
            for folder, msg in walk_errors:
                counts["NG"] += 1
                ng_list.append(f"{folder}{os.sep}(フォルダを読み取れません)")
                println(f"  [NG] {folder}  フォルダを読み取れません: {msg}")
                w.writerow([folder, "(フォルダを読み取れません)", "NG", msg])
            out.flush()
        except KeyboardInterrupt:
            interrupted = True
            ex.shutdown(wait=False, cancel_futures=True)
        else:
            ex.shutdown()

    println()
    print("===== " + ("中断しました（ここまでの結果）" if interrupted else "結果") + " =====")
    print(f"OK   : {counts['OK']}")
    print(f"警告 : {counts['警告']}")
    print(f"NG   : {counts['NG']}")
    if ng_list:
        print("\nNG のファイル:")
        for line in ng_list[:30]:
            print(f"  {line}")
        if len(ng_list) > 30:
            print(f"  ...ほか {len(ng_list) - 30} 件（CSV を確認してください）")
    print(f"\n所要時間: {int(time.time() - t0)} 秒")
    print(f"レポート: {report}")
    pause_if_needed(pause)


if __name__ == "__main__":
    main()
