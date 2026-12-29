# 3〜5台で目録の継続配布を確認する

発行者 A、複製を配る B、停止後に初めて購読する C の順に試す。
4〜5台なら D と E を中継または新規購読に割り当てる。
全員が同じ版の p2pXiv を使い、時計を合わせ、端末ごとに異なる独立回線を使う。
端末 A〜E と回線 L1〜L5 は自己申告。住所、IP アドレス、実名をラベルに使わない。

## 公開前の準備

[公開範囲と注意事項](CATALOG.md)を全員が確認し、各自が公開通信に同意したときだけ実行する。
公開 DHT と Torrent の参加者には接続元などが伝わる。配布済みデータの回収は保証できない。
API は各端末内でのみ使い、外部に公開しない。実資料や通常の保存先を使わない。

1. A が `python -c "import secrets; print(secrets.token_hex(8))"` で試行 ID を発行する。
2. 各自、下の例の `$trial` と `$device` を置き換える。指定の保存先が未使用と確認し、専用プロセスを起動する。C は再告知確認まで起動を待つ。`--peer`、`--subscribe`、手渡しの署名付き参照、事前のデータコピーを使わない。
3. A は「目録」で選択・紹介とも空の目録を一度発行し、発行を停止する。専用公開鍵を取得して試行 ID と共に全員が信頼できる経路で照合する。秘密鍵やトークン、版、info hash、参照ファイルを参加者に渡さない。
4. A は試行固有の、自己作成した再配布可能なテスト PDF を1件だけ登録し、一時停止のままにする。PDF のプロパティや書誌も公開してよい内容にする。

```powershell
$trial = '<小文字16進16桁>'
$device = 'A'
$root = "data-trial-$trial-$device"
if (Test-Path -LiteralPath $root) { throw '未使用の保存先が必要です' }
uv run --frozen --python 3.11 python -B p2pxiv.py --public --empty --data $root --port 8765
```

以降は各端末の別の PowerShell でリポジトリ直下から実行する。各自の役割と回線に合わせて変数を置き換える。
A の公開鍵は `(Invoke-RestMethod http://127.0.0.1:8765/api/catalog).publisher` で取得できる。

```powershell
$trial = '<同じ試行 ID>'
$key = '<照合した小文字16進64桁の試験公開鍵>'
$device = 'A'
$line = 'L1'
$logs = "data-trial-logs-$trial"
New-Item -ItemType Directory -Path $logs -ErrorAction Stop | Out-Null
$opts = @('--trial', $trial, '--pubkey', $key, '--device', $device, '--line', $line, '--accept-public-trial')
```

## 進行順

1. A が目録を発行する。終了コード 0 と `ok: true` を確認してから次の手順を参加者に伝える。試験記録そのものは全員の完了後に集める。

```powershell
$paper = (Invoke-RestMethod http://127.0.0.1:8765/api/papers).items[0].id
python -B tools/catalog_trial.py publish @opts --paper $paper --out "$logs/A-publish.json"
```

2. B（必要なら D、E も）が公開鍵だけで購読し、署名検証済みの目録の配布と DHT 再告知に同意して複製を有効にする。全中継端末で成功するまで A は停止しない。

```powershell
python -B tools/catalog_trial.py relay @opts --out "$logs/$device-relay.json"
```

3. A が発行を停止し、成功後にサーバー側の端末で Ctrl+C を押して p2pXiv を終了する。試験が終わるまで A を再起動しない。

```powershell
python -B tools/catalog_trial.py stop @opts --paper $paper --out "$logs/A-stop.json"
```

4. B など中継端末は起動を続け、停止後の定期再告知を待つ。周期は1時間。目安として65分後に各中継端末で次を実行し、`replica_announced_at` が A の停止完了より新しいことを確認する。このコマンドは現在の成功時刻を読む。古ければ待って新しいファイル名で再確認する。長時間の継続を測る場合は2時間以上待って同じ確認を行う。

```powershell
python -B tools/catalog_trial.py confirm @opts --out "$logs/$device-confirm.json"
```

5. 全員の再告知確認後、C など新規購読者が未使用の環境で起動して公開鍵のみで購読する。

```powershell
python -B tools/catalog_trial.py observe @opts --out "$logs/$device-observe.json"
```

6. 集計担当は各段階の JSON だけを集める。次は3台の例。追加端末の中継には `relay` と `confirm` の両方、新規購読には `observe` を加える。

```powershell
python -B tools/catalog_trial.py summary "$logs/A-publish.json" "$logs/B-relay.json" "$logs/A-stop.json" "$logs/B-confirm.json" "$logs/C-observe.json"
```

`records_match` は同じ試行・公開鍵・版・目録 info hash、取得元 DHT、転送中継の成功と実施順を記録上で照合した結果。
`seconds_after_stop` は発行停止から最初の新規購読開始までの秒数。参加者の記録は自己申告で、別端末・独立回線・プロセス終了・特定の中継からの受信や古い DHT 情報の消滅を独立には証明しない。
失敗時は元の記録を残し、端末の「目録」で状態を確認する。待機の既定は600秒で、`--timeout` で変更できる。
コマンド失敗時も購読や配布が続く場合がある。終了時は複製配布と発行を停止し、各端末で Ctrl+C。やり直しは新しい試行 ID・保存先・鍵を使う。

## PDF 転送と整合性の別試験

目録の複製では PDF は配布されない。目録試験の記録を確定した後、別途全員の同意を得て次を行う。

1. A を同じ試験専用保存先で再起動し、目録の発行停止を確認する。元の試験 PDF の SHA-256 を `(Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash` で算出し、PDF の配布を開始する。
2. B は目録から対象を選び、内容と容量を確認して受信を開始する。完了した PDF の SHA-256 を A と照合し、B の配布継続を確認して A を終了する。
3. C は初めてその PDF を受信し、同じ SHA-256 になるか確認する。各自の `$path` には確認する PDF のパスを指定する。試行 ID、時刻、端末ラベル、転送完了と一致の可否のみを別記し、配布を停止する。
