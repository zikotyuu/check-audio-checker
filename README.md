# check-audio

HDD故障後などに、音声ファイルが壊れていないかを確認する簡易ツールです。
ffmpeg で各ファイルを最後までデコードし、OK / 警告 / NG を判定して CSV に出力します。

## 使い方（exe 版・Python 不要）

1. [Releases](../../releases)（または Actions の Artifacts）から `check_audio_win.zip` をダウンロードして解凍
2. チェックしたいフォルダを **`check_audio.exe` にドラッグ&ドロップ**（複数フォルダを同時にドロップしてもOK）
   - ダブルクリックした場合は、フォルダ選択ダイアログが開きます
3. 画面で、今どのフォルダのどのファイルを検査中かをリアルタイムで確認できます
4. 結果の CSV が `check_audio.exe` と同じフォルダに作成されます（1件ごとに書き込むので、途中で止めても残ります）

壊れかけのHDDでは、コマンドプロンプトから `check_audio.exe D:\Music -j 1 --no-pause` のように
同時処理数を減らして実行してください。

## CSV の形式

| フォルダ | ファイル名 | 判定 | 詳細 |
|---|---|---|---|
| (直下) | top.wav | OK | |
| AlbumA | 01.mp3 | OK | |
| | 02.mp3 | OK | |
| | 03.flac | NG | （エラー内容） |
| AlbumB\Disc1 | 01.mp3 | OK | |

- フォルダ欄は、ドロップしたフォルダ**より下**のサブフォルダ名です（直下のファイルは `(直下)`）。
- 直前の行と同じフォルダの場合、フォルダ欄は空になります。
- 複数フォルダをドロップした場合のみ、先頭にドロップしたフォルダ名が付きます。
- 読み取れなかったフォルダは、ファイル名欄に `(フォルダを読み取れません)` と記録されます。

## GitHub で exe をビルドする

1. このフォルダの中身をそのまま GitHub のリポジトリに push
2. リポジトリの **Actions** タブ → **Build Windows exe** → **Run workflow**
3. 完了後、実行結果ページの **Artifacts** から `check_audio_win` をダウンロード

Release として公開したい場合は、タグを push します。

```
git tag v1.0
git push origin v1.0
```

## 自分のPCで Python のまま使う

```
python check_audio.py D:\Music
```

ffmpeg が必要です（`winget install Gyan.FFmpeg`）。

## 判定

| 判定 | 意味 |
|------|------|
| OK | 最後まで問題なくデコードできた |
| 警告 | デコードはできたが軽微なエラーあり（一部欠損の可能性） |
| NG | 読み込み失敗・0バイト・デコードエラー |

## 注意

- zip に同梱される ffmpeg は [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)（GPL ビルド）です。個人利用が前提です。
- 無音部分の欠損など、デコードエラーにならない破損は検出できません。
