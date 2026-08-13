# AI Walking Guide

> 何でもない街を、少しだけ面白く歩くためのAI街歩きガイド。

**A local walking-guide experiment built by a non-engineer. It combines map candidates, terrain clues, place-name context, and evidence-limited explanations to make ordinary streets more curious.**

観光名所だけではなく、いつもの住宅街にある坂、谷戸、旧道、水路、寺社、石碑に目を向けます。

## Demo

公開用の `Example Region` は完全に架空の地域です。架空の旧道、谷地形、坂、石碑、森の門、水路跡を、根拠の種類と「現地で見る点」を分けて表示します。

![AI Walking Guide search screen](docs/assets/ai-walking-guide-home.png)

検索すると、候補の品質スコア、説明、出典、現地で確認する手掛かりが表示されます。

![AI Walking Guide route screen](docs/assets/ai-walking-guide-route.png)

検索地点からの推奨訪問順と、30分・60分・90分のテーマ別コースも確認できます。距離は直線距離による概算で、道路ナビではありません。

![AI Walking Guide demo](docs/assets/ai-walking-guide-demo.gif)

[MP4版デモ動画](docs/assets/ai-walking-guide-demo.mp4)

## なぜ作ったか

私は50歳の文系営業職で、ソフトウェアエンジニアではありません。

知らない観光地を調べるだけなら、検索サイトで十分です。作りたかったのは、毎日見ている道を「なぜここに坂があるのか」「この地名は何を残しているのか」という視点で歩き直す道具でした。

## 何ができるか

- 現在地、住所、緯度・経度のいずれかを検索地点にする
- OpenStreetMap/Overpassの候補と、地域ごとのローカル資料を組み合わせる
- 旧道、地形、石造物、寺社、水路、地名などを候補として整理する
- 根拠・推測・現地で見る点を分けて説明する
- 候補を距離、説明可能性、地域固有性、根拠の状態などで評価する
- 推奨訪問順と30/60/90分のテーマ別コースを作る
- 地図、Markdown、JSON、HTML、読み上げ原稿として結果を保存する
- APIキーを設定した場合だけ、候補評価の補助にOpenAI APIを使う

## 実際の利用イメージ

1. 近所の地点を入力する
2. 周囲にある「気になる痕跡」を候補から選ぶ
3. その場所で見るべきものを確認する
4. 直線距離の概算コースを参考に歩く
5. 現地で見た事実と、自分の推測を分けて記録する

音声ガイドや道路ネットワークに基づく徒歩ナビは、この公開サンプルの実装範囲には含めていません。読み上げ用の短い原稿は保存できます。

## How it works

```mermaid
flowchart LR
  A["Map / terrain / POI data"] --> B["Search candidates"]
  C["Fictional local sample data"] --> B
  B --> D["Evidence enrichment"]
  D --> E["Quality ranking and filtering"]
  E --> F["Walking guide and route candidates"]
  F --> G["Streamlit mobile-friendly UI"]
  F --> H["HTML / Markdown / JSON exports"]
  I["Optional OpenAI scoring"] -.-> E
```

外部APIが使えない場合も、ローカルの架空地域モデルを使って候補を表示できます。公開デモではネットワーク結果と架空ローカル資料を混同しないよう、サンプル側の出典を明示しています。

## Architecture

候補をたくさん並べることより、説明できる候補だけを残すことを優先しています。推測は事実として扱わず、出典のない候補はスコアを下げます。推奨ルートはMVPの最近傍順であり、実際の道路・立入可否・安全性は現地確認が必要です。

## Technology

- Python 3.11+
- Streamlit
- Requests / OpenStreetMap Nominatim / Overpass（任意の外部取得）
- Folium（地図表示）
- SQLite（キャッシュ・フィードバック・ローカル登録）
- Optional: OpenAI API for candidate scoring only

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Usage

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

または、Windowsでは `run.bat` を実行します。初期サンプル地点は、緯度・経度入力で `35.005000, 139.005000` を使うか、住所入力で `Example Region` を試せます。住所入力は外部ジオコーディングを使うため、再現性の高い公開デモでは緯度・経度入力を使っています。

## Sample data

`sample-data/` には架空の地域だけを置いています。

- `regions.json`: 架空地域の範囲
- `example_region/places.json`: 石碑、門、坂、水路などの候補
- `example_region/historical_roads.json`: 架空の旧道候補
- `example_region/terrain_features.json`: 架空の谷戸・地形候補
- `example_region/place_names.json`: 架空の地名資料
- `example_region/sources.json`: `example.com` のサンプル出典

これらは実在の場所・歴史資料ではありません。実データへ置き換える場合は、公開情報として独立に確認した出典だけを使ってください。

## Privacy / Security

- APIキー、Cookie、Authorizationヘッダー、個人の位置履歴をリポジトリに保存しない
- 初期データは架空地域だけで、実在住所・自宅座標・利用履歴を含めない
- キャッシュ、ログ、出力HTML、SQLite、ローカル登録データはGit管理外へ出す
- OpenAI APIは `OPENAI_API_KEY` がある場合だけ有効になる
- 公開デモではネットワーク由来の候補と架空ローカル資料を画面上で区別する
- 立入禁止地へ誘導せず、推奨訪問順は道路ナビではないことを表示する

監査メモは [`docs/PUBLIC_SAFETY_AUDIT.md`](docs/PUBLIC_SAFETY_AUDIT.md) に記録しています。

## Project status

公開サンプルとして、候補検索、根拠付き説明、品質フィルタ、テーマ別コース、地図・ファイル出力を実装しています。個人の記憶を読むアダプター、実際の徒歩道路経路、音声出力は将来構想であり、この公開版では有効化していません。

## English summary

AI Walking Guide is a local walking-guide experiment for making ordinary neighborhoods more interesting. It combines map candidates with fictional local sample evidence, terrain and place-name clues, quality filtering, and approximate walking courses. The public sample contains no personal location data; route distances are straight-line estimates, not turn-by-turn navigation.
