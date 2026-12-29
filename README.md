# p2pXiv

p2pXiv は、購読した発行者の目録を手元で検索し、選んだ論文の PDF を BitTorrent で共有するアプリです。
気になる論文は、タイトルや著者、DOI などの書誌情報だけをライブラリに登録し、後から PDF を受信できます。
ブラウザーと MCP 対応の AI エージェントから、同じライブラリを検索して PDF を閲覧できます。

| やりたいこと | 読むところ |
| --- | --- |
| サンプル PDF で試す | [起動](#起動) · [同じ端末での転送](#配布範囲) |
| 発行者の公開鍵から論文を探す | [分散目録を使う](#分散目録を使う) |
| 自分の論文を配る | [論文の追加と共有](#論文の追加と共有) · [目録の発行と複製](#目録の発行と複製) |
| 論文の版や引用、査読・検証の記録を調べる | [発行者ごとの記録](docs/CATALOG-RELATIONS.md) |
| AI エージェントで論文を検索する | [MCP から使う](#mcp-から使う) |
| Human-Slop-Papers の事例を調べる | [事例の検索と更新](#human-slop-papers-を検索して更新を確認する) |

## 起動

次の手順では Git と [uv](https://docs.astral.sh/uv/) を使います（Windows、Python 3.11 で動作確認済み）。
初期設定では、BitTorrent の通信先は同じ端末内に限られます。

```powershell
git clone https://github.com/RNA4219/p2pXiv.git
cd p2pXiv
uv run --frozen --python 3.11 python p2pxiv.py
```

初回は[ライブラリ](http://localhost:8765/)を開くと、図解入りのサンプル PDF が3件表示されます。
新しい保存先で空のライブラリから始めるには、起動コマンドの末尾に `--empty` を付けてください。
終了するときは、起動したターミナルで `Ctrl+C` を押します。

![起動直後のライブラリに並ぶ3件のサンプル PDF](docs/screenshots/library-ja.png)

## 表示言語

下の表はアプリの画面と共有ガイドを6言語で開くためのリンク集です。
アプリを初めて開くとブラウザーの優先言語で表示され、画面上部やダイアログの言語メニューで変更できます。
選んだ言語はブラウザーに保存されますが、URL に `?lang=en` などの指定があれば、そちらが優先されます。
論文のタイトル、著者名、概要は原文のままです。

| 言語 | ローカル画面 | 共有ガイド |
|---|---|---|
| 日本語 (`ja`) | [開く](http://localhost:8765/?lang=ja) | [P2Pで共有する方法](https://jimoto-llm.org/mirror-audit.science/seed/ja/) |
| English (`en`) | [Open](http://localhost:8765/?lang=en) | [How to share via P2P](https://jimoto-llm.org/mirror-audit.science/seed/en/) |
| 简体中文 (`zh`) | [打开](http://localhost:8765/?lang=zh) | [如何通过 P2P 分享](https://jimoto-llm.org/mirror-audit.science/seed/zh/) |
| 한국어 (`ko`) | [열기](http://localhost:8765/?lang=ko) | [P2P로 공유하는 방법](https://jimoto-llm.org/mirror-audit.science/seed/ko/) |
| Español (`es`) | [Abrir](http://localhost:8765/?lang=es) | [Cómo compartir por P2P](https://jimoto-llm.org/mirror-audit.science/seed/es/) |
| Français (`fr`) | [Ouvrir](http://localhost:8765/?lang=fr) | [Partager en P2P](https://jimoto-llm.org/mirror-audit.science/seed/fr/) |

起動時の案内とヘルプ、MCP ツールの説明は、画面の言語にかかわらず、`--lang` を省略すると日本語になります。
英語で表示するには、起動コマンドの末尾に `--lang en` を付けてください。

## 論文の追加と共有

1. 「論文を追加」で PDF、既存の `.torrent`、マグネットリンクのいずれかを選びます。
2. 登録後の確認にチェックを入れるか、登録後に詳細または転送一覧から開始ボタンを押します。ファイル名、合計サイズ、配布範囲を確認して開始します。閉じると登録は残り、本体の転送は始まりません。
3. 詳細から `.torrent` を保存するか、マグネットリンクをコピーして相手に渡します。
4. 「転送」で進捗を確認します。受信完了後は一時停止するまで配布を続けます。

受け取る側は通常の BitTorrent クライアントだけでも参加できます。
「ライブラリ」では端末に登録した資料を、「目録」では購読中の発行者の書誌もまとめて検索できます。
検索語は端末内で処理します。公開ネットワーク全体を列挙する機能はありません。

## 分散目録を使う

手元で購読と発行を試すには、[同じ端末で2つのノードを起動する手順](docs/CATALOG.md#同一端末で試す)を使ってください。
インターネット上の目録を購読するには、接続先に IP アドレスが伝わる[公開モード](#配布範囲)を使います。
端末内で試していた場合は `Ctrl+C` で終了し、`p2pXiv` フォルダーで次のコマンドを実行してください。

```powershell
uv run --frozen --python 3.11 python p2pxiv.py --public
```

公開モードでは発行者が署名した目録の参照先を定期的に確認し、受信済みの目録はオフラインでも検索できます。

初期状態では、どの発行者の目録も購読していません。
購読先を選んだら、発行者から受け取った公開鍵の64桁すべてを、信頼できる別の経路で照合してください。
発行者の [招待 JSON](docs/CATALOG.md#初期購読候補を配る) を `--starter FILE` で読み込むと、購読前に候補を確認できます。
PDF の受信中は、取得済みの部分を他の利用者にも配布します。

1. [「目録」](http://localhost:8765/#catalog)の「購読先」に公開鍵、`magnet:?xs=urn:btpk:…`、招待 JSON のいずれかを貼り付け、「購読する」を押します。
2. 購読先が「更新済み」になったら論文を検索し、「出典と版」で発行者を確認します。
3. 「一時停止で追加」を押すと、PDF を受信せずに書誌がライブラリに保存されます。検索後に目録が更新されていた場合は登録が止まるので、再検索して書誌とライセンスを確認してください。
4. PDF が必要になったら、「転送」と「転送前の確認」で順に「ファイル情報を取得」を押し、配布元に接続します。
5. ファイル名、合計サイズ、空き容量、配布範囲を確認し、「受信を開始」か「開始せずに閉じる」を選びます。

API や [MCP](#mcp-から使う)（`--mcp-read-only` を指定していない場合）から転送を開始すると、Web の確認画面を経ずに受信が始まります。
以下は、同梱のサンプルを使って端末内で目録を検索した例です。

![端末内で「サンプル研究室」の目録を検索した例。論文の下に「出典と版」と「一時停止で追加」があります](docs/screenshots/catalog-ja.png)

<details>
<summary>「転送前の確認」でファイル名、容量、配布範囲を見る</summary>

![同じサンプルの .torrent を登録し、「受信を開始」を押す前の確認画面を開いた例](docs/screenshots/transfer-ja.png)

</details>

ライブラリには、選んだ発行者が記載したタイトル、著者、概要、分野、ライセンス、DOI と、[取得元の情報](docs/CATALOG.md#最初の購読)が残ります。
購読を解除してアプリを再起動した後も、登録した論文を著者名や DOI で検索できます。
論文のマグネットリンクだけを直接登録した場合は、発行者の目録にある書誌は付きません。

### 目録の発行と複製

「自分の目録」で共有する書誌と紹介先（読者に購読候補として紹介したい発行者）を選び、配布範囲を確認します。
新たに登録した論文を目録に載せるには、次の発行時にその論文を選んでください。
購読先の「目録の複製を維持」で「複製を開始」を選ぶと、発行元の停止後も自分の端末から署名付きの目録を配布できます。
複製の対象は目録だけで、PDF の受信や配布は論文ごとに開始します。

### 空き容量の確認

「転送」には、保存先の空き容量、受信中の残り容量、新たに使える容量の目安が表示されます。
容量未確定のマグネットは、情報取得後に本体のサイズを判定します。
同時受信分を含めて空きが足りない場合は受信を開始しません。受信中も約5秒ごとに確認し、
空きが不足した場合は新しく登録された受信から必要な分だけ停止します。空き容量を確認できないときも受信を停止します。
他の受信を一時停止するか空きを増やし、対象の受信を手動で再開してください。
表示は見積もりで、他のアプリが使う領域や一時ファイル用の領域を確保するものではありません。

## 配布範囲

**初期設定では BitTorrent も同じ端末内に限定しています。** 外部の DHT、トラッカー、ピア交換を無効にしています。
同じ端末で実際に PDF を交換するには、上のプロセスを停止し、別々のターミナルで次の2行を1行ずつ実行します。

```powershell
uv run --frozen --python 3.11 python p2pxiv.py --bt-port 48901
uv run --frozen --python 3.11 python p2pxiv.py --empty --data data-reader --port 8766 --peer 127.0.0.1:48901
```

[配布側](http://localhost:8765/) で配布中の論文のリンクをコピーし、[受信側](http://localhost:8766/) の「論文を追加」からマグネットを登録して転送を開始します。
同じ PDF を受け取れたか、両方の詳細で SHA-256 を比べられます。

外部へ配布するときだけ `--public` を指定します。公開モードは初期状態が空で、保存先は `data-public/` です。
DHT とピア交換を有効にし、対応するトラッカーも利用します。ルーターのポート自動開放は行いません。
新規 PDF の torrent はトラッカーを含まないため、相手が DHT を使えるか、既知のピアに直接接続できる必要があります。
配布元が停止している場合や双方の接続条件によっては転送が始まりません。

公開モードではネットワーク上の相手に IP アドレスや参加中の torrent が伝わることがあります。
再配布できるファイルだけを共有してください。受信した `.torrent` をそのまま渡す際は非公開トラッカーや個人用 URL の有無にも注意してください。
Web 画面と MCP はどちらのモードでも端末内専用です。Web 画面には利用者別の認証がないので、信頼できる端末で使ってください。

## 地元LLMのミラーをZIPで受け取る

| 配布元 | 収録内容 | 最新の torrent |
|---|---|---|
| [Audit Science ミラー](https://jimoto-llm.org/mirror-audit.science/seed/) | 公開索引・集計・オフライン閲覧コード | [Audit Science を取得](https://jimoto-llm.org/mirror-audit.science/seed/latest.torrent) |
| [Human-Slop-Papers](https://jimoto-llm.org/mirror-audit.science/seed/human-slop-papers/) | AI 論文・実装の検証事例、再現用コード、形式証明、ライセンス | [Human-Slop-Papers を取得](https://jimoto-llm.org/mirror-audit.science/seed/human-slop-papers/latest.torrent) |

Human-Slop-Papers は [GitHub の main](https://github.com/King-of-Jimoto/Human-Slop-Papers) を約5分ごとに確認し、更新時に新しい ZIP と torrent を公開します。既存の torrent は取得した版のままです。新版は上のリンクから追加してください。[関連ツール・論文と公開実装](https://jimoto-llm.org/mirror-audit.science/seed/human-slop-papers/#resources) も参照できます。再現コードは自動実行されません。外部データや依存関係は各事例の手順に従ってください。

1. 上の表から受け取りたい資料の torrent を保存します。
2. 起動中の p2pXiv を停止し、`uv run --frozen --python 3.11 python p2pxiv.py --public` で起動します。
3. [ライブラリ](http://localhost:8765/) の「論文を追加」→「.torrent」で保存したファイルを追加し、題名を押して「受信を開始」を選びます。
4. 受信後は「転送」で題名を押すと「ZIPの保存先」が表示されます。表示は `data-public/`（`--data` 指定時はそのフォルダー）からの相対パス `objects/<infohash>/<ファイル名>.zip` です。

この Web Seed は公開モードで、上記の `.torrent` に記載された地元LLMの ZIP に限り利用できます。マグネットリンクには Web Seed が引き継がれません。
通常のピアとも送受信するため、相手に IP アドレスが見えます。配布を止めるには「一時停止」を選んでください。

### ZIPの保存履歴と照合

ライブラリの「ZIPの保存履歴」には、この端末に登録した地元LLM形式の ZIP が登録日時の新しい順に並びます。
対象は `.torrent` に地元LLMの配布URLがあり、配布URLの末尾とファイル名が同じ `<SHA-256>.zip` である単一ファイルです。
マグネットだけで登録した資料は対象外です。新版の torrent は別の版として追加でき、旧版も残ります。

受信完了時、保存済みの版を読み込む起動時、配布の再開時に SHA-256 を照合します。
詳細から「ZIPを再照合」を押すと、ネットワークから取得し直さず手元のファイルを検査できます。
照合中はその ZIP の転送を一時停止します。一致しない場合、ファイルがない場合、読み取れない場合は停止したままになります。
元の ZIP を `objects/<infohash>/<SHA-256>.zip` に戻して「ZIPを再照合」を押し、一致を確認してから必要に応じて転送を再開してください。

詳細には初回照合成功と最終照合の日時が表示されます。いずれも手元での記録です。
照合で確認できるのはファイル名に含まれるハッシュと内容の一致までです。発行元の本人確認や研究内容の評価には使えません。
別の保存先へのバックアップや、配布元の新版の自動取得は行いません。

## Human-Slop-Papers を検索して更新を確認する

[事例の配布ページ](https://jimoto-llm.org/mirror-audit.science/seed/human-slop-papers/ja/#resources) で再現方法と報告状況を絞り込めます。事例名の機械翻訳には誤りがあり得ます。判断するときは各事例の原文を確認してください。

受信済みの ZIP を検索・比較するには、p2pXiv のルートで次のコマンドを実行します。CMake 3.22 以降、Ninja、C と C++17 のコンパイラーが必要です。初回の設定時に zlib と nlohmann/json を取得して SHA-256 を確認します。

```sh
cmake -S native -B native/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build native/build
ctest --test-dir native/build --output-on-failure
```

1. MCP の `search_papers` で `Human-Slop-Papers` を探し、受信を完了した版の `id` を使います。
2. `search_cases` に `{"id":"<受信した版のID>","repro_kind":"torch-cpu","status":"upstream-reported"}` を渡すと、CPU 版 PyTorch で再現でき、開発元に報告済みの事例を返します。`q` は原文の題名・フォルダー名・分類・出典 URL・再現方法・報告状況を検索します。結果の `case_url` は収録時のコミットを指します。
3. 手元に2版あれば `compare_cases` の `id` に基準の版、`new_id` に比較先を指定します。画面でも受信した事例集の詳細から比較できます。両ツールは ZIP 内のコードを実行せず、検索語やファイルを外部に送りません。

公開モードの詳細画面で「更新を確認」を押すと、地元LLMから比較用の目録と同期情報を取得します。結果は最大5分間再利用します。p2pXiv が元サイトに直接問い合わせたり、新しい ZIP を自動で受信したりすることはありません。

- **ミラーとの一致**は、受信済み ZIP とミラー配布版の SHA-256 を比較した結果です。
- **元サイトの最終確認**は、ミラーが GitHub の確認に最後に成功した日時です。端末のタイムゾーンで表示します。直近の同期に失敗した場合は、前回の成功日時と警告が表示されます。同期情報を取得できない場合や、照会中に版が切り替わった場合は、時刻を「不明」として比較結果を表示します。

開発時の[更新表示の確認手順とQAツール](qa/README.md)には、同期に失敗した場合と復旧した場合を含む5件のテストケースがあります。

比較の単位は事例フォルダーで、名称変更は削除と追加になります。項目と収録ファイルの変更検知に CRC32 を使い、受信 ZIP はファイル名に含まれる SHA-256 と照合します。出所の確認には配布ページの SHA-256 も参照してください。

## MCP から使う

AI からの操作を読み取り専用にするには、次のように起動します。

```powershell
uv run --frozen --python 3.11 python p2pxiv.py --mcp-read-only
```

このプロセスの全 MCP クライアントに、状態確認、端末検索、目録検索、版・引用・査読記録、詳細表示、PDF 本文取得の6ツールを提供します。
認証は引き続き必要です。本文は読み取れるため、接続先は信頼できるクライアントに限定してください。
Web 画面の操作と既存の転送は継続できます。オプションを省くと目録からの追加や事例集の検索と比較を含む15ツールを利用できます。

Streamable HTTP の接続先は `http://localhost:8765/mcp` です。
初回起動時に保存先に作られる `mcp.token` を、クライアントの Bearer トークンに設定します。
環境変数を使うクライアントの場合は、起動するシェルで次のように読み込めます。

```powershell
$env:P2PXIV_MCP_TOKEN = (Get-Content -Raw -LiteralPath .\data\mcp.token).Trim()
```

クライアントから各リクエストに `Authorization: Bearer <トークン>` を送ります。トークンは共有しないでください。
接続例は [公式 Python SDK を使った結合テスト](tests/test_mcp_live.py) にあります。

起動時に `mcp.token` を検査します。リンクを使わず、空白を含まない印字可能な ASCII 文字で
32 文字以上、末尾の改行を含めて 4,096 バイト以内の 1 行にしてください。通常は自動生成したまま使えます。
Unix では起動ユーザーが所有し、他のユーザーに権限を与えない設定が必要です（例 `chmod 600 data/mcp.token`）。
Windows では保存先のアクセス権を利用者自身に限定してください。検査に失敗しても既存のファイルは書き換えません。

| 操作 | ツール |
|---|---|
| 接続状況を確認 | `node_status` |
| 検索、詳細の確認 | `search_papers`、`get_paper` |
| 受信済みの事例を検索、2版を比較 | `search_cases`、`compare_cases` |
| 購読中の書誌を含む横断検索 | `search_catalog` |
| 版・引用・被引用・査読と検証記録を出典別に取得 | `paper_relations` |
| [検索時の目録の版を指定して一時停止で追加](docs/CATALOG.md#mcp-で取得する) | `acquire_paper`（`pubkey`、`id`、`catalog_seq`、`catalog_infohash` が必須） |
| PDF 登録、受信の準備 | `publish_pdf`、`import_torrent`、`import_magnet` |
| 転送の開始、一時停止 | `start_transfer`、`pause_transfer` |
| torrent を保存 | `export_torrent` |
| PDF の指定ページをテキストで取得 | `read_pdf_text` |

MCP のファイル入力は保存先の `inbox/` に置いたファイル名を指定します。書き出し先は `outbox/` です。
本文取得は1ページずつ、既定4,000字、最大10,000字です。画像の OCR は行いません。
PDF や書誌情報に含まれる指示は外部からのデータとして扱ってください。

## 互換性と制限

- [libtorrent](https://www.libtorrent.org/) がピースの交換と検証を担当します。新規 PDF から作るファイルは [BitTorrent v1](https://www.bittorrent.org/beps/bep_0003.html) 形式です。
- 題名、著者、概要などは `info` 辞書の外にある `p2pxiv` キーに記録します。書誌情報だけの違いで info hash は変わりません。マグネットだけで受信したときは追加の書誌情報は伝わりません。
- 新規 PDF は100 MiB、`.torrent` は4 MiB、受信対象は1件あたり2 GiB、2,048ファイルまでです。複数ファイルでは最初の PDF を閲覧できます。
- 目録は SQLite、受信データは保存先の `objects/` に保管します。保存先を複数プロセスで共有しないでください。

[設計と agent-protocols の利用箇所](docs/ARCHITECTURE.md) も参照してください。

## 検証

| 試験条件 | 確認したこと |
| --- | --- |
| [公開回線の2台](docs/acceptance/AC-20261229-05.md) | 発行者の公開鍵だけで公開 DHT から目録の参照先を取得し、選んだ PDF を一時停止後に受信。原本と全バイトが一致 |
| [同じ端末内の3ノード](tests/test_catalog_replica.py) | 発行元と最初の DHT を停止した後、複製を持つノードが再告知し、新しい購読者が目録と PDF を取得 |
| [目録の差分転送](tests/test_catalog_delta.py) | 端末内で335,527バイトの目録を更新し、269,991バイトを再利用。受信は変更した1ピースの65,536バイト |
| [書誌の保持](tests/test_catalog_integration.py) | 同じ論文に複数の書誌があっても、選んだ発行者の書誌を保持。購読解除と再起動の後も著者名と DOI で検索 |

独立した3〜5回線で発行元を停止した後の再配布は、目録と PDF のどちらも未検証です。
参加者の同意や端末ごとの準備は[公開回線での試験手順](docs/FIELD-TRIAL.md)を参照してください。

開発の入口は [HUB.codex.md](HUB.codex.md) です。固定した Workflow Cookbook と導入先の検査は [RUNBOOK.md](RUNBOOK.md) を参照してください。

Web 画面の翻訳と目録操作は Node.js で `node --test tests/web_i18n.test.mjs tests/web_catalog.test.mjs` を実行して検証できます。

```powershell
uv run --frozen --python 3.11 python -m pytest -q tests/
```

同一端末で別ノード間の torrent・マグネット転送、MCP、Web API、契約形式を検証します。
`aria2c` が PATH にあれば、独立したクライアントとの双方向転送と PDF のバイト一致も検証します。
外部の公開ピアに試験データは送りません。

## ライセンス

p2pXiv 本体と [同梱のサンプル](examples/) は [MIT](LICENSE) です。
利用者が登録した論文には、それぞれの権利者による条件が適用されます。
[libtorrent 2.0.16 のライセンス](docs/libtorrent-LICENSE) と
[agent-protocols のライセンス](docs/agent-protocols/LICENSE) を同梱しています。
