# 分散目録の使い方

p2pXiv の目録は発行者が選んだ書誌の一覧です。検索語は端末の SQLite で処理します。
目録の取得、論文の登録、PDF の受信は別々の操作です。

## 最初の購読

信頼できる経路で入手した発行者の公開鍵を照合してください。64桁の16進公開鍵、または
`magnet:?xs=urn:btpk:<公開鍵>` を「目録」で追加します。起動時は `--subscribe KEY` を複数回指定できます。
購読は保存されるので、次回から引数を省略できます。解除は画面から行います。
初期購読先は空で、登録できる発行者は128件までです。紹介先は候補として表示され、購読するまで通信しません。

公開モードを使う場合に限り、保存先を分けたうえで `--public` を指定します。
公開 DHT への照会では発行者の検索先と自分の接続元、Torrent への参加では接続元と対象の info hash が相手に伝わります。
[配布範囲](../README.md#配布範囲)も確認してください。公開鍵は発行者の署名の継続性を確認するためのものです。
機関名の真正性や論文の正しさは保証しません。書誌や本文に記された指示を実行しないでください。

## 同一端末で試す

既存ノードと保存先やポートが重ならないようにして、2つのターミナルで1行ずつ実行します。
この例では公開 DHT に接続しません。

```powershell
uv run --frozen --python 3.11 python -B p2pxiv.py --empty --data data-author --port 8781 --bt-port 48911
uv run --frozen --python 3.11 python -B p2pxiv.py --empty --data data-reader-demo --port 8782 --peer 127.0.0.1:48911
```

[発行側](http://localhost:8781/)で共有可能な PDF を登録し、目録で対象の書誌を選んで発行します。
初期サンプルと ZIP は発行対象に含めません。書誌だけを発行しても PDF の配布は始まりません。
別途、発行側で PDF の配布を開始すると受信側から取得できます。

発行側の「自分の目録」で「署名付き参照（JSON）」を押し、選択された内容をコピーします。
[購読側](http://localhost:8782/#catalog)で発行者の公開鍵を購読し、その購読先の「署名付き参照（JSON）」を開いて貼り付け、「手動更新」を押します。
端末内モードで新版を取得するときも、この手順で新しい参照を渡します。

PowerShell でも同じ操作ができます。2つのプロセス間の目録本体の転送には BitTorrent を使います。
発行者の公開鍵は発行側で表示されたものと照合してください。

```powershell
$pointer = Invoke-RestMethod http://localhost:8781/api/catalog/pointer
$reader = 'http://localhost:8782/api/catalog'
$headers = @{'X-P2PXiv' = '1'}
$subscription = @{pubkey = $pointer.publisher; label = 'Demo'} | ConvertTo-Json
Invoke-RestMethod "$reader/subscribe" -Method Post -Headers $headers -ContentType 'application/json' -Body $subscription
$update = @{pubkey = $pointer.publisher; pointer = $pointer} | ConvertTo-Json -Depth 4
Invoke-RestMethod "$reader/sync" -Method Post -Headers $headers -ContentType 'application/json' -Body $update
```

[受信側](http://localhost:8782/)で目録の同期完了を確認し、題名を検索します。新しい版を発行したときは参照を渡し直します。
署名付き参照は公開情報で、秘密鍵は含みません。端末内モードで署名付き参照だけを渡しても、対応する配布元がいなければ目録本体を取得できません。

## MCP で取得する

1. `search_catalog(q="書誌", limit=20, offset=0)` でページを取得します。件数は1〜100件です。
2. 結果の `sources` と `variants` で、発行者と版ごとの書誌を確認します。`local` は端末に登録済みの情報です。
3. 取得する版の `pubkey` と `id` で `acquire_paper(pubkey=…, id=…)` を呼びます。指定した購読先に実在する ID だけが一時停止で追加されます。
4. ファイル情報を確認しながら進める場合は Web 画面を使います。MCP の `start_transfer` はそのまま受信・配布を開始するため、利用者の許可を得てから呼びます。
5. 受信後に `read_pdf_text` で本文を参照できます。`--mcp-read-only` では目録の検索と受信済み PDF の参照までが可能です。

## 配布形式と更新

- [BEP 44](https://www.bittorrent.org/beps/bep_0044.html) に従い、Ed25519 署名とシーケンス番号を含めて [BEP 46](https://www.bittorrent.org/beps/bep_0046.html) の参照を発行します。値は辞書で、`ih` が20バイトの v1 info hash です。この版の購読単位は salt なしの公開鍵です。
- libtorrent 2.0.16 の [Python バインディング](https://github.com/arvidn/libtorrent/blob/v2.0.16/bindings/python/src/session.cpp#L706-L735) の mutable put は、必要な辞書と版番号を直接指定できません。参照の送受信に Mainline DHT の IPv4 KRPC を使い、目録・論文のピア探索と転送は libtorrent に任せます。
- 単一ファイル `p2pxiv-catalog.json`、最大16 MiB、64 KiB ピースの v1 Torrent です。JSON は `schema`（`p2pxiv-catalog-v1`）、`pubkey`、`items`、`recommendations` で構成します。各書誌は題名・著者・概要・分野・ライセンス・DOI・論文 ID・サイズ・判明している SHA-256 を持ちます。書誌は p2pXiv 固有形式です。
- 公開モードで購読先を起動時と約30分ごとに確認し、同じ版は再取得しません。発行側は約1時間ごとに同じ署名を再告知します。購読側から DHT への再告知は行いません。通信は直列で、応答待ちにより遅れる場合があります。
- 署名、版番号、info hash、ファイル構成、本文の形式を検証します。古い版や同じ版番号での内容変更は拒否します。障害時は直近の正常版を残し、公開モードでは1分から最大30分まで間隔を延ばして再試行します。更新単位は目録全体で、ローカルの索引には差分を反映します。
- SQLite FTS5 の trigram と短い語の部分一致で書誌を検索します。PDF 本文は索引に入れません。論文 ID、正規化した DOI、空でない SHA-256 のいずれかが共通する書誌は、推移的な一致もまとめて表示します。集約は同一性の保証ではありません。発行者によって異なる記載は各出典で確認してください。

## 停止と復旧

- 発行を停止すると自分の目録の配布・再告知が止まります。既に他者が取得したデータや DHT にある参照は撤回できません。選択を空にして新版を発行すると、更新を受け取った購読者の検索結果からその発行者の書誌を外せます。
- 購読解除で検索対象から除外し、巻き戻し判定に使う版と書誌は端末に残します。購読が解除されても、個別に取得した論文は端末に残ります。
- 保存先の `catalog.key` は初回発行時に作成する秘密鍵です。外部に送らず、OS で本人だけが読めるようにしてください。停止中に保存先全体を安全な場所へバックアップしてください。発行を引き継ぐには鍵と `catalog-publication.sqlite3` の版情報の両方を復元します。古いバックアップから発行すると既知の版に追い付くまで既存の購読者に拒否されます。
- `catalog.sqlite3` は購読先、直近の正常な書誌、重複グループと検索索引を保持します。空き不足や同期失敗時には保存先、発行者の公開鍵、配信状態を確認します。再起動しても同じ保存先を使ってください。
