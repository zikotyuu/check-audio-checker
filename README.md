# check-audio

HDD故障後などに、音声ファイルが壊れていないかを確認する簡易ツールです。
ffmpeg で各ファイルを最後までデコードし、OK / 警告 / NG を判定して CSV に出力します。

## 使い方（exe 版・Python 不要）

1. [Releases](../../releases)（または Actions の Artifacts）から `check_audio_win.zip` をダウンロード
2. 解凍して `check_audio.exe` をダブルクリック
3. チェックしたいフォルダを選択
4. 結果が画面と CSV（選んだフォルダ内）に出力されます

壊れかけのHDDでは、コマンドプロンプトから `check_audio.exe D:\Music -j 1` のように
同時処理数を減らして実行してください。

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
