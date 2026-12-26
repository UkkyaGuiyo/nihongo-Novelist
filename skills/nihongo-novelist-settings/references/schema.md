# 正本の形式 v1（Python 3.11 以上）

## 1. ファイルと識別子

一作品一ルート。UTF-8 の TOML を正本とし、作業用の小説原稿とは別の名前で保持する。次の七ファイルはすべて必須。空の配列は `records = []` などで初期化する。最初の一件は空配列の宣言を消し、`[[records]]` に置き換える。以後は配列要素を末尾へ追記する。

| ファイル | 内容 |
|---|---|
| project.toml | schema=1、work、title、chapters、indent、forbidden |
| world.toml | records：世界・出来事・物品などの fact |
| characters.toml | records：人物の fact と mind |
| plot.toml | records：scene と reveal |
| threads.toml | records：thread と close |
| decisions.toml | decisions：設定の承認・却下・撤回 |
| workflow.toml | approvals：段階承認 |

これら七ファイルに加え、任意で voices.toml（声カード、§8）を置ける。なくてもよい。

ID は ASCII 英字で始まる英数字・ハイフン・アンダースコア、最大64文字。設定項目と decisions の ID は作品内一意。承認ゲートの ID は別の名前空間。人物、章、場面は安定した ASCII ID とし、表示名は人物事実（例：key="mina.name"、owner="mina"）にする。key は英字始まり、英数字・ドット・ハイフン・アンダースコアで最大128文字、問い一つに対応する。at、order、due は0以上2^53−1以下の整数、seq は同範囲の正整数。真偽値は整数と見なさない。

project.toml の work は作品固定ID、title は表示名、chapters は重複なしの章ID配列、indent は all（全段落）/narration（会話を除く）/off、forbidden は重複なしの空でない一行文字列配列。空の禁止語一覧は []。chapters を作者の許可なしに増やさない。章は短編でも一つ登録できる。

## 2. 共通欄

全 records に id、seq、kind、source が必須。source は原稿の版と場所または作者の指示をたどる参照。needs は任意の重複なし ID 配列で、成立に必須の既登録項目を指す。表にない項目は禁止。seq は全 records と decisions で一意、登録・判断順を表す。各ファイル内の seq は昇順にする。作中順 at と読者順 order は別物。同じ出来事でも、回想は at が小さく order が大きくなりうる。時点を機械の日時に変換しない。挿入を考え10ずつ間隔をあけてもよい。

## 3. kind ごとの追加欄

| kind | 必須 | 任意・条件 |
|---|---|---|
| fact | form=event/state、key、at、value | characters の fact は owner 必須、world は owner 禁止。world のみ always=true/false 可 |
| mind | who、fact、at、mode=knows/mistaken/unaware、basis | mistaken のみ belief 必須 |
| scene | chapter、scene、at、order、pov、cast（人物ID配列）、focus（事実key配列）、threads（伏線ID配列）、summary | pov は cast 内のIDまたは omniscient。focus は場面時点に存在する確定事実キー、threads は確定伏線を指す |
| reveal | fact、order、chapter | 読者に真相を提示する位置だけを登録する |
| thread | role=promise/texture、order、chapter、cue | promise のみ question 必須、due 任意。texture に question/due 不可 |
| close | thread、outcome=paid/released、order、chapter、detail | promise にだけ対応。paid は原稿の版と箇所を source に示す |

文字欄は前後空白なし、空でない文字列。chapter は project.chapters に存在する。参照する fact、thread および needs は登録時点で先行登録済みであること。mind の at は参照事実の at 以上。knows の答えは fact.value から読む。mistaken の belief は真相と同一値にしない。未記録の認識は unaware と断定しない。未来の事実を知る予言そのものは、予言した出来事として別項目にする。

一つの key の確定事実は form と owner が共通。event は同じ key に一件。state は同じ key, at に一件、指定 at 以下の最新値を採用する。行を上書きせず人物属性の変遷を保存する。mind の who/fact/at、scene の chapter/scene と order、reveal の fact/order、close の thread は確定集合内で重複不可。close.order と due は thread.order 以上。released を回収に数えない。章番号と order の意味上の整合、実際の原稿での提示・回収、話者の同一性は作者と確認する（スクリプトでは内容解釈しない）。

## 4. 状態

新規項目は proposed。判断履歴を順に適用し、confirmed/rejected/retired を導出する。 `status` は書き込まない。

| 判断 | 変更 |
|---|---|
| confirm | proposed → confirmed |
| reject | proposed → rejected |
| retire | confirmed → retired |

decision は id、seq、evidence、confirm、reject、retire をすべて持つ。三配列は重複なし、少なくとも一つ非空、相互に重複不可。evidence は作者がIDと内容を認めた参照。保留は判断を追加しない。判断は一括で適用し、確定依存・競合・時点規則をその都度確認する。撤回済み項目の復活は別IDを提案する。過去の record と decision を変更しない。実データ全体の検証と前版との追記検証は `validate_settings.py ROOT --against OLD`。履歴照会は `--history mina.item`、伏線の時点別一覧は `--threads-at 20`。

## 5. 段階承認

workflow.toml の approvals は id/stage/chapter/sha256/prior/evidence を持つ。stage は concept, outline, scene, draft, final。chapter は全体段階では空文字、章別では登録ID。prior は concept で空文字、以後は直前段階の最新承認ID。sha256 は成果物の UTF-8 バイト列（改行も対象）の小文字16進64桁。evidence は作者の明示承認参照。承認候補は gate.py prepare で出力し、実際に承認したハッシュを一致確認する。

| stage | 直前段階 | 成果物（ROOT からの相対パス） |
|---|---|---|
| concept | なし | workflow/concept.md |
| outline | concept | workflow/outline.md |
| scene | outline | workflow/章ID/scene.md |
| draft | 同章の scene | workflow/章ID/draft.txt |
| final | 同章の draft | workflow/章ID/final.txt |

`gate.py ROOT check STAGE` は着手前の直前段階まで、`completed STAGE` は指定段階自身までの承認の鮮度を検証する。章別には `--chapter ID` が必須。再承認は別IDを追加し、成果物が同一でも古い先行承認を指す後続承認は失効する。 `validate` は台帳の形式検証のみ。ハッシュは承認を偽造できない認証手段ではなく、承認対象の版を照合する手段である。

## 6. 章パックと本文検査

`build_context.py ROOT CHAPTER` は確定 scene を order 順に並べ、各 scene の focus と always の世界事実だけを選び（登場人物の属性も必要な key を focus に列記する）、at 時点の事実を見せる。mind は視点人物、reveal は order 以下、thread は scene.threads から選び、close は当時の order 以下に限定する。作者向け真相、視点人物の知識、読者向け開示を別欄に置く。未来の章の属性や未確定事実を根拠にしない。必要なキーが focus にないときは作者へ設定の照会を求める。章パックは正本ではない。

`check_manuscript.py ROOT TEXT` の入力は UTF-8 テキスト、一非空行を一段落とする。空本文、指定の字下げ、禁止語の行内完全部分一致を検査。narration では先頭空白を除いた最初が「または『の行を除外する。正規化、形態素判定、例外推定、修正文生成はしない。行・列は1始まりのコードポイント。終了コード0=問題なし、1=候補あり、2=入力や設定が無効。その他のスクリプトは成功0、エラー2。

禁止語の初期値として、AI が書きがちな決まり文句のリストを references/banned-expressions.toml に同梱する。使うときはその中身を project.toml の forbidden へ転記する（検査が読むのは project.toml だけ）。一覧は活用形も拾えるよう語幹で登録してある。初期値は一律の禁止ではなく、作品の語り口に必要な表現は作者の判断で外してよい。

## 7. 更新境界

tomllib は読み取り専用。全スクリプトは入力を変更せず、JSON/Markdown/候補TOMLを標準出力に出す。設定変更は人間または明示許可されたエージェントがテキスト差分として反映する。複数ファイルを変更するときは独立コピーで候補を検証し、実ファイルには一人の書き手のみが排他的に反映する。作業中の並行読取も止める。失敗時は更新前の一式から全体を復元し再検証する。POSIX/Windows 共通の複数ファイル原子書込みや署名認証は実装範囲外であり、排他・復旧を確保できない環境では差分案だけを返す。

## 8. 声カード（任意）

人物の声の特徴を一枚にまとめる参照資料。作品ルートに voices.toml を置き、`[[voices]]` を人物ごとに最大一枚まで書く。ファイルがなければ無効ではなく、検証はそのまま通る。

| 欄 | 型 | 内容 |
|---|---|---|
| owner | 人物ID（必須） | カードの対象。fact の owner か mind の who として登録済みの人物だけを書ける |
| style | 文字列 | 話し方。文の長さ、正確さ、無駄の有無 |
| never | 文字列配列（重複なし） | 絶対に言わないこと。言葉そのものを列挙する |
| habit | 文字列配列（重複なし） | 好きな言葉・口癖 |
| pressure | 文字列 | 追い詰められたときの出方 |
| goal | 文字列 | 会話から大抵何を得ようとするか |

声カードは承認履歴の対象ではない。状態（proposed/confirmed）を持たず、decisions にも書かない。作者が直接保守する資料であり、変更は通常の編集で行う（§7 の追記検証の対象にもならない）。検証（validate_settings.py）は、ファイルがある場合に限り、欄の有無と型、owner の重複と実在だけを検査する。カードの内容が本文に合っているかは機械では判定しない。口癖や方言は補助であり、カードの核はその人物の語彙と対立への向き合い方である。作った後は、台詞から名前を隠して話者が分かるかで検証する。
