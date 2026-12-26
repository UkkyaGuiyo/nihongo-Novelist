# 改稿観測のファイル形式 v1

作品ごとに revision-history.toml を別ファイルにする。これは文体観察であり作品設定ではない。最初は schema=1, observations=[], decisions=[]。配列に初めて要素を書くときは空配列宣言を置き換え、以後は表を追記する。本文ファイルの中身を複製しない。

## observations

| 欄 | 内容 |
|---|---|
| id | 観測の一意ID |
| work / narrator / register / pattern | 作品ID、語り手ID、narration/dialogue/mixed、傾向ID（この4値で集計） |
| scene | 対応する場面の固定ID |
| category | compression, expansion, dialogue_balance, ending, rhythm, word_choice, viewpoint, other |
| hypothesis | 何をどんな条件で変えるという仮説。同じ集計キーでは固定 |
| before_sha256 / after_sha256 | compare の出力から取得した64桁ハッシュ |
| source | 誰の原稿で作者が分析・収集を許したか追跡できる参照 |
| evidence | 版・行・差分ブロックなどの参照。本文の大量引用はしない |
| support / counter / unchanged / uncertain | 非負整数。少なくとも一つ正 |
| replaces | 同じ集計キー・同じ場面の再分析では直前の観測ID。初回は省略 |

各カウントの単位は事前に決めた比較機会（一つの段落、文末、同じ意味の説明など）。同じ機会を重複して集計しない。方向に合う変更は support、反対方向は counter、そのままなら unchanged、対応・作者意図や分類が曖昧なら uncertain。設定訂正など明確な対象外はカウントから除外する。未変更の箇所も原稿を読み、観測機会を恣意的に選ばない。同じ場面で10回行われた変更は10機会でも独立場面は一つ。

再分析で replaces を追記すると旧観測は履歴に残るが現行集計から外れる。異なる初稿/改稿を同一場面に使う場合も一つの現在観測に絞る。仮説や分類条件を変える場合は新しい pattern を使う。誤った観測を撤回したい場合は作者へ確認し、根拠を示した再分析で置き換える。削除依頼は別途ファイルのバックアップも含めて明示的に処理する。

## decisions

id（観測IDも含め一意）、work、narrator、register、pattern、action、evidence、basis が必須。action は adopt または withdraw。adopt では rule（作者が選んだ助言文）も必須、basis は同じ傾向に属する観測IDの重複なし配列で少なくとも一件の支持観測を含む。withdraw では rule は禁止、basis は []。evidence は作者の明示承認・撤回指示の参照。採用状態は最後の判断から計算する。作者が助言文を変えたら新しい adopt を追記する。

## 集計の意味

support/(support+counter+unchanged) を観測された支持率として示す。分母ゼロなら null。不明数は別に示す。high は支持場面3以上、支持率2/3以上かつ反例のある場面1以下。medium は high でなく支持場面2以上。その他 low。優先度は私案の検討順で、統計学的信頼度ではない。標本の偏り、場面選択、作者の方針変更に影響される。既存の採用は集計値の変化で自動撤回も更新もしない。再検討を提案するだけにする。

スクリプトは compare/report/adopted のすべてで書込みをしない。明示許可された追記案のみ編集対象とする。同一ライターで検証・読み戻しを実施する。採用前の観測を draft に渡さない。採用時の適用範囲は作品/語り手/register の完全一致。複数話者の場面は区分ごとに照会する。
