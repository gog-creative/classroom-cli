# classroom-cli

自分の Google Classroom の**お知らせ**と**資料**を、全部のクラスをまとめて手元で読む・探すための道具。
コマンドとしても、Claude などの AI から使う MCP サーバーとしても動く。

- Classroom には一切書き込まない（読むだけ）。
- パスワードは保存しない。最初に1回、開いたブラウザで自分でログインする。以後はそのログイン状態を使う。
- 取ってきた内容は自分の PC の中にだけ置く。

## 入れ方（Windows）

1. **uv を入れる**（Python とこの道具をまとめて入れてくれる）。PowerShell で:

   ```powershell
   winget install --id=astral-sh.uv -e
   ```

   入れたら PowerShell を開き直す。

2. **この道具を入れる。** このリポジトリを clone したフォルダで:

   ```powershell
   uv tool install .
   ```

   ブラウザは PC の Chrome か Edge を使うので、別に落とす必要はない。

3. **ログインする**（最初に1回）:

   ```powershell
   classroom login
   ```

   ブラウザが開くので、学校の Google アカウントで Classroom にログインする。ホーム画面が出たら勝手に閉じる
   （閉じなければ PowerShell で Enter）。続けてクラスの一覧が番号つきで出るので、同期するクラスの番号を
   打つ（全部なら `all`）。選んだクラスだけ最初の取り込みが始まる（多いと数分かかる）。

## 使い方（コマンド）

```powershell
classroom news                    # 全クラスの投稿を新しい順に
classroom news -c 数学            # クラス名の一部で絞る
classroom news --since 2026-12-01 # この日以降
classroom show 812345678901       # 投稿1件の全文・添付・コメント
classroom search 小テスト 範囲     # 検索（空白区切りは AND）
classroom files 第3回 -c 物理      # 資料を探す（ファイル名と投稿の文の両方で当てる）
classroom download 1AbCdEf...     # 資料をダウンロード（file_id は files / show に出る）
classroom courses                 # 同期しているクラスの一覧
classroom use                     # 同期するクラスを選び直す（番号で選ぶ）
classroom use 数学 物理            # クラス名の一部で選ぶ（--all で全部に戻す）
classroom sync                    # 今すぐ取り直す（--full で全部）
classroom where                   # データの置き場所
```

読む前に、データが30分以上古ければ自動で取り直す。**クラスを指定したとき（`-c 音楽` や、AI が教科を指定して
調べたとき）は、そのクラスだけを取り直す**ので速い。指定しないときは `classroom use` で選んだクラス全部を見る。
選んでいないクラスも、指定して聞けば取りに行く。取り直したくないときは `classroom --offline news`。
ダウンロードしたファイルは `ダウンロード\classroom` に入る。Google ドキュメント・スライドは PDF になる。

## AI から使う（MCP）

**Claude Code** なら:

```powershell
claude mcp add classroom -- classroom-mcp
```

**Claude Desktop** なら、まず置き場所を調べる:

```powershell
where.exe classroom-mcp
```

出てきたパスを、設定ファイル（Claude Desktop の「設定 → 開発者 → 設定を編集」で開く
`claude_desktop_config.json`）の `mcpServers` に書く。パスの `\` は `\\` に二重にする。

```json
{
  "mcpServers": {
    "classroom": { "command": "（where.exe で出たパス）" }
  }
}
```

AI が使える道具: `list_courses` / `list_posts` / `search_posts` / `get_post` / `find_materials` /
`download_material` / `refresh`。

## 置き場所

| もの | 場所 |
|---|---|
| 取ってきた内容 | `%LOCALAPPDATA%\classroom-cli\data.json` |
| ブラウザのログイン状態 | `%LOCALAPPDATA%\classroom-cli\browser-profile\`（**Cookie が入っている。人に渡さない**） |
| ダウンロード | `%USERPROFILE%\Downloads\classroom\` |

ログアウトしたいときは `browser-profile` フォルダを消す。

## 設定（環境変数、なくてよい）

| 名前 | 意味 | 既定 |
|---|---|---|
| `CLASSROOM_CLI_BROWSER` | 使うブラウザ（`chrome` / `msedge` / `chromium`） | Chrome → Edge の順に試す |
| `CLASSROOM_CLI_STALE_MINUTES` | これより古ければ読む前に取り直す（分） | 30 |
| `CLASSROOM_CLI_COMMENT_DAYS` | 差分取得でもコメントを見直す期間（日） | 14 |
| `CLASSROOM_CLI_HOME` / `CLASSROOM_CLI_DOWNLOADS` | 置き場所を変える | 上の表 |

## 仕組みと限界

- Classroom の画面が裏で使っている非公式の通信を、ログイン済みのブラウザの中から呼んでいる。公式の API の申請は
  要らない代わりに、Google が画面を更新すると壊れることがある（そのときはエラーになり、件数が黙って減ることはない）。
- クラスの一覧はホーム画面のリンクから拾う。**アーカイブ済みのクラスは対象外**。
- 対象はストリームに流れてくる投稿（お知らせ・課題・資料の通知）。先生がストリームに通知を出さない設定にした
  授業タブだけの資料は、まだ拾えない。
- 取得は30分ごとの差分と、1日1回の全件。投稿1件ごとにコメントと添付を別々に取りに行くので、**初回は数分かかる**
  （投稿500件で約1分が目安）。2回目からは新しい投稿と、最近の投稿のコメントだけを見るので速い。コメントの見直しは、
  差分でも毎日の全件でも、14日より新しい投稿だけ。それより古い投稿のコメントまで取り直したいときは
  `classroom sync --full`。
- 取得中はブラウザのログイン状態を1つのプロセスしか使えないので、コマンドと AI が同時に取りに行くと片方が待つ。

## 試験

```sh
uv run --with pytest pytest tests
```

Google にはつながない試験（取り込みの流れ・表示・クラス一覧の読み取り）。本物の Classroom での確認は `classroom login` → `classroom news`。
