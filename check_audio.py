#!/usr/bin/env python3
"""
音声ファイル破損チェックツール

フォルダ内の音声ファイルを ffmpeg で最後まで実際にデコードし、
壊れているファイルを見つけます。結果は画面と CSV に出力されます。

使い方:
  python check_audio.py D:\\Music          フォルダを指定
  python check_audio.py                   引数なしならフォルダ選択ダイアログ
  python check_audio.py D:\\Music -j 2    同時処理数を2に（壊れかけHDD向け）

ffmpeg は、このプログラムと同じフォルダにあればそれを、なければ PATH から探します。

判定:
  OK   : 最後まで問題なくデコードできた
  警告 : デコードはできたが軽微なエラーが出た（一部欠損の可能性）
  NG   : 読み込み失敗・0バイト・デコードエラー
"""

import argparse
import csv
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

AUDIO_EXTS = {
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus",
    ".wma", ".aif", ".aiff", ".ape", ".wv", ".mka", ".amr", ".mp2",
}

TIMEOUT_SEC = 600  # 1ファイルあたりの最大待ち時間
FFMPEG = "ffmpeg"


def find_ffmpeg():
    """同じフォルダの ffmpeg を優先し、なければ PATH から探す"""
    base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    for name in ("ffmpeg.exe", "ffmpeg"):
        local = base / name
        if local.is_file():
            return str(local)
    return shutil.which("ffmpeg")


def check_file(path: Path):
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
        return "警告", err[:300]
    return "OK", ""


def collect_files(root: Path):
    files = []
    for p in root.rglob("*"):
        try:
            if p.is_file() and p.suffix.lower() in AUDIO_EXTS:
                files.append(p)
        except OSError:
            continue
    return sorted(files)


def pick_folder():
    try:
        import tkinter as tk
        from tkinter import filedialog
        tk.Tk().withdraw()
        return filedialog.askdirectory(title="チェックするフォルダを選択")
    except Exception:
        return input("チェックするフォルダのパスを入力: ").strip().strip('"')


def pause_if_needed(interactive):
    """ダブルクリック起動時、ウィンドウがすぐ閉じないようにする"""
    if interactive:
        try:
            input("\nEnterキーで終了します...")
        except EOFError:
            pass


def main():
    global FFMPEG
    ap = argparse.ArgumentParser(description="音声ファイル破損チェック")
    ap.add_argument("folder", nargs="?", help="チェックするフォルダ")
    ap.add_argument("-j", "--jobs", type=int, default=4, help="同時処理数 (既定: 4)")
    args = ap.parse_args()
    interactive = args.folder is None  # 引数なし = ダブルクリック起動とみなす

    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        print("エラー: ffmpeg が見つかりません。")
        print("ffmpeg.exe をこのプログラムと同じフォルダに置くか、PATH を通してください。")
        pause_if_needed(interactive)
        sys.exit(1)
    FFMPEG = ffmpeg

    folder = args.folder or pick_folder()
    if not folder:
        print("フォルダが選択されませんでした。")
        pause_if_needed(interactive)
        sys.exit(1)
    root = Path(folder)
    if not root.is_dir():
        print(f"エラー: フォルダが見つかりません: {root}")
        pause_if_needed(interactive)
        sys.exit(1)

    print(f"ファイルを検索中: {root}")
    files = collect_files(root)
    total = len(files)
    print(f"{total} 件の音声ファイルを検査します。\n")
    if total == 0:
        pause_if_needed(interactive)
        return

    results = []
    counts = {"OK": 0, "警告": 0, "NG": 0}

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        futures = {ex.submit(check_file, f): f for f in files}
        for i, fut in enumerate(as_completed(futures), 1):
            f = futures[fut]
            status, detail = fut.result()
            counts[status] += 1
            results.append((status, str(f), detail))
            if status != "OK":
                print(f"[{status}] {f}\n       {detail}")
            if i % 50 == 0 or i == total:
                print(f"  ... {i}/{total} 件完了")

    order = {"NG": 0, "警告": 1, "OK": 2}
    results.sort(key=lambda x: (order[x[0]], x[1]))

    name = f"audio_check_{datetime.now():%Y%m%d_%H%M%S}.csv"
    report = root / name
    try:
        out = report.open("w", newline="", encoding="utf-8-sig")
    except OSError:
        report = Path.cwd() / name  # 読み取り専用などの場合
        out = report.open("w", newline="", encoding="utf-8-sig")
    with out:
        w = csv.writer(out)
        w.writerow(["判定", "ファイル", "詳細"])
        w.writerows(results)

    print("\n===== 結果 =====")
    print(f"OK   : {counts['OK']}")
    print(f"警告 : {counts['警告']}")
    print(f"NG   : {counts['NG']}")
    print(f"レポート: {report}")
    pause_if_needed(interactive)


if __name__ == "__main__":
    main()
