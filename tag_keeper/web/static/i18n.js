// 画面の表示言語（日本語・英語）。
//
// - 既定はブラウザの言語（navigator.languages）。画面上部で切り替えると、この端末のブラウザに覚える
// - 変数を含む文は、ソースで t('{n} 件を選択中', { n }) のように書き、言語ごとの語順で組み立てる
// - 固定の文（ボタン名など）と、サーバーから来る文（カテゴリ名・段階名など）は、表示されたテキストを辞書で訳す。
//   ファイル名・パス・タグなど利用者のデータ（translate="no"・.path・.mono・.chip など）は訳さない
// - 辞書に無い文は日本語のまま出す
'use strict';

const I18N_EN = {
  // --- 検索の結果での一括操作・初回の案内・見つからない画面（0.28） ---
  'チェックを付けると、まとめてタグ付け・移動・削除ができます。': 'Tick items to tag, move or delete them together.',
  '選択を解除': 'Clear selection', '選んだものに付ける・外すタグ': 'Tag to add to or remove from the selection',
  '保存した検索・タグ・属性': 'Saved searches, tags and attributes', 'メニュー': 'Menu',
  '画面が見つかりません': 'Page not found', 'この URL の画面はありません。上のメニューから選んでください。': 'There is no page at this URL. Pick one from the menu above.',
  '管理するフォルダを登録する': 'Register a folder to manage',
  '設定ファイル（{path}）に、管理したいフォルダを次のように書いて保存し、この画面を再読み込みしてください。ファイルが無ければ作ります。':
    'Add the folder you want to manage to the config file ({path}) as below, save it and reload this page. Create the file if it does not exist.',
  '読み込んだら「最新にする」を押すと、ファイルの一覧を作ります。フォルダの中には何も書き込みません。':
    'Then press “Refresh” to list the files. Nothing is written into the folder.',
  '設定ファイル': 'Config file', '隔離先': 'Quarantine', 'スナップショット': 'Snapshots', 'バージョン': 'Version',
  '効いているファイル {files} 件（フォルダからの継承を含む）／直接付けたもの {count} 件': 'Applies to {files} files (including tags inherited from folders) / set directly on {count}',
  '＋ で検索に含め、⊘ で除きます。件数は、そのタグが効いているファイルの数です（フォルダからの継承を含む）。': 'Use + to include and ⊘ to exclude. The count is the number of files the tag applies to (including tags inherited from folders).',
  'タグが1つも効いていないもの（未整理）だけを出します。フォルダから継承したタグも数えます。': 'Shows only items with no tag at all (unsorted). Tags inherited from folders count as tags.',
  'タグなしだけ': 'Untagged only',
  'フォルダから継承したタグを見ず、ファイルやフォルダに直接付けたタグだけで探します。': 'Ignores tags inherited from folders and matches only tags set directly on the file or folder.',
  '直接付けたタグだけで探す': 'Match direct tags only',
  '最近': 'Recent', '最近の追加・更新': 'Recently added and modified', '並び順': 'Order', 'パスの順': 'By path',
  '更新が新しい順': 'Recently modified first', '追加が新しい順': 'Recently added first', '追加日時': 'Added', 'さらに読み込む': 'Load more',
  '更新・追加が新しい順を選ぶと、ほかの条件が無くても全ファイルを新しい順に並べます（フォルダの構造に関係なく）': 'Choosing a newest-first order lists every file newest first, even with no other condition (regardless of folder structure)',
  '最近の追加・更新を見るときは、並び順で「更新が新しい順」か「追加が新しい順」を選んでください。': 'To see recent additions and changes, choose "Recently modified first" or "Recently added first" as the order.',
  'すべて選ぶ': 'Select all',
  // --- 上部・共通 ---
  'ルート': 'Roots', 'ルート名': 'Root', 'ファイル': 'Files', '整理': 'Inbox', 'タグ': 'Tags', 'プラン': 'Plans',
  '読み込み中…': 'Loading…', 'やめる': 'Cancel', '実行する': 'Run', '閉じる': 'Close',
  '実行中': 'Running', '完了': 'Done', '失敗': 'Failed', '再試行': 'Try again', '付ける': 'Add', '外す': 'Remove',
  'ダウンロード': 'Download', '新しいタブで開く': 'Open in a new tab', 'フォルダを開く': 'Open folder', 'プレビュー': 'Preview',
  '名前': 'Name', 'サイズ': 'Size', '更新日時': 'Modified', '状態': 'Status', 'パス': 'Path', '理由': 'Reason',
  '件数': 'Items', '容量': 'Size', 'フォルダ': 'Folders', '合計': 'Total', '作成': 'Created', '候補': 'Candidates',
  '個数': 'Copies', '余分': 'Wasted', '時点': 'When', '時点:': 'As of:', '今': 'Now', '無い': 'None',
  '見る': 'View', '読めません': 'Unreadable', '中身': 'Contents', '採用': 'Accept', 'ファイルと内容': 'File and content',
  '言語': 'Language', 'テーマ': 'Theme', 'ブラウザに合わせる': 'Follow the browser', 'ライト': 'Light', 'ダーク': 'Dark',
  'OS に合わせる': 'Follow the system',

  // --- 処理の進み具合 ---
  'ログ': 'Log', '失敗しました': 'Failed', '終わりました': 'Finished',
  '件': 'items',

  // --- ルート ---
  '最新にする（走査＋ハッシュ）': 'Refresh (scan + hash)', '走査だけ': 'Scan only', 'レポートとプランの作成': 'Report and plans',
  'ハッシュ計算済み': 'Hashed', '最後の走査': 'Last scan', '消失の確定を保留': 'Disappearances on hold',
  'まだ走査していません。': 'Not scanned yet.', 'ルートがありません。': 'No roots.',
  '{d}日': '{d} days', '消失の確定を保留（{n} 件）': 'Disappearances on hold ({n})',
  '次の走査でも見えなければ、消えたと確定します。': 'If they are still missing at the next scan, they are recorded as gone.',
  '最後の走査から {age} たっています。カタログ（タグの検索・レポート・移動の追従）が今のファイルと合っていない可能性があります。':
    'The last scan was {age} ago. The catalog (search, report, following moves) may not match the files any more.',
  '設定の [scan] auto_refresh で、自動で最新にできます。': 'Set [scan] auto_refresh in the config file to refresh automatically.',
  '自動で最新にします（{m} 分ごと{sync}）。': 'Refreshed automatically (every {m} min{sync}).', 'と、同期が終わるたび': ' and after each sync',
  '自動では最新にしません。': 'Not refreshed automatically.',
  '同期: 待機中': 'Sync: idle', '同期中…': 'Syncing…', '同期: 順番待ち': 'Sync: waiting its turn', '同期: 基準の作り直しが必要': 'Sync: needs a resync', '同期: 中断': 'Sync: interrupted',
  '同期中: {root}': 'Syncing: {root}', '（{when} に開始）': '(started {when})',
  '開始しています': 'Starting', '一覧を作っています': 'Listing files', '差分を調べています': 'Finding changes', '変更を反映しています': 'Applying changes',
  'クラウドから取り込んでいます': 'Downloading from the cloud', 'クラウドへ送っています': 'Uploading to the cloud', '一覧を更新しています': 'Updating listings',
  '変更はありません': 'No changes', '仕上げています': 'Finishing',
  '反映 {done} / {total} 件（{pct}%）': 'Applied {done} / {total} ({pct}%)', 'コピー {done} / {total}': 'Copied {done} / {total}',
  '削除 {done} / {total}': 'Deleted {done} / {total}', '一覧 {n} 件': 'Listed {n}', '転送 {done} / {total}': 'Transferred {done} / {total}',
  '転送の残り {eta}': 'Transfer {eta} left', 'エラー {n} 件': '{n} errors',
  '同期が終わりました: {root}': 'Sync finished: {root}', '同期が失敗しました: {root}: {message}': 'Sync failed: {root}: {message}',
  '同期を始めます: {root}': 'Starting sync: {root}', '今すぐ同期': 'Sync now',
  '同期: cloud-sync（{service}）。整理プランを実行するときは、定期の同期を止めてから隔離・移動します。変更が多いときだけ、その場で削除を反映してから再開します（少なければ次の定期の同期に任せます）。': 'Sync: cloud-sync ({service}). When a plan is applied, the scheduled sync is stopped before items are quarantined or moved. A large change is synced right away before the schedule resumes; a small one waits for the next scheduled sync.',
  '最後に成功: {when}': 'Last success: {when}', '定期の同期は止まっています。': 'The scheduled sync is stopped.',
  '実行すると、cloud-sync の定期の同期（{service}）を止め、動いている同期が終わるのを待って隔離・移動します。変更が多いときだけ、その場で削除をクラウドへ反映してから再開します（少なければ次の定期の同期に任せます）。': 'Running it stops the scheduled cloud-sync ({service}), waits for a running sync to finish, then quarantines or moves. A large change is synced to the cloud right away before the schedule resumes; a small one waits for the next scheduled sync.',
  '同期: 稼働中': 'Sync: running', '同期: 停止中': 'Sync: stopped', '同期: 失敗': 'Sync: failed', '同期: 状態を読めません': 'Sync: unknown state',
  '撮らない': 'none',

  // --- レポート ---
  'レポートを作っています…': 'Building the report…', 'プランを作る': 'Create a plan',
  '選んだカテゴリの候補を、隔離するプランにまとめます。作った後に1件ずつ外せます。ファイルはまだ動きません。':
    'Puts the candidates of the chosen categories into a plan that quarantines them. You can untick items afterwards. Nothing moves yet.',
  'カテゴリを1つ以上選んでください': 'Choose at least one category', '整理の候補': 'Probably not worth keeping',
  '内容が同じファイル': 'Identical files', '要確認': 'Review',

  // --- プラン ---
  'まだプランがありません。ルートの「レポートとプランの作成」から作れます。': 'No plans yet. Create one from “Report and plans” on a root.',
  '隔離中': 'Quarantined', '未実行': 'Not run', '実行済み': 'Applied', '一部を取り消し': 'Partly undone', '取り消し済み': 'Undone',
  '途中で停止': 'Interrupted', '同期停止中': 'Sync stopped', 'ID': 'ID',
  '隔離を空にした': 'Quarantine emptied', '完全に削除した': 'Deleted for good', '消せなかった: {detail}': 'Could not delete: {detail}',
  '隔離した {n} 件（{size}）を完全に削除します。': 'This permanently deletes the {n} quarantined items ({size}).',
  '削除したものは、この画面からは元に戻せません。このプランの取り消しもできなくなります。': 'Deleted items cannot be brought back from this page, and this plan can no longer be undone.',
  '対象: {path}': 'Target: {path}',
  '削除の前後にスナップショットを撮ります（snapper: {config}）。スナップショットが残っている間は、そこから手作業で取り出せますが、ディスクの容量もその間は戻りません。':
    'Snapshots are taken before and after (snapper: {config}). While they are kept you can still copy items out of them by hand, but the disk space is not freed until they expire.',
  'スナップショットは撮りません。削除したものは取り出せません。': 'No snapshots are taken. Deleted items cannot be recovered.',
  '隔離を空にしますか？': 'Empty the quarantine?', '完全に削除する': 'Delete for good', '隔離を空にする（{size}）…': 'Empty quarantine ({size})…',
  '隔離フォルダには合計 {size} があります。プランを開くと、取り消すか、隔離を空にできます。': 'The quarantine folder holds {size} in total. Open a plan to undo it or to empty its quarantine.',
  '隔離フォルダに残っているものがありません': 'Nothing is left in quarantine',
  '変わっていないか確認': 'Check for changes', '実行する…': 'Run…', 'プランを削除': 'Delete plan',
  'パスで絞り込む': 'Filter by path', 'チェックを外したものは実行しません（自動で保存）': 'Unticked items are skipped (saved automatically)',
  '大量の削除になります。': 'This is a big deletion.', 'プランを実行しますか？': 'Run this plan?',
  'スナップショットは撮りません': 'No snapshots are taken', '移す直前に、プランの作成時から変わったものは飛ばします': 'Anything that changed since the plan was made is skipped',
  'クラウドからは消えますが、隔離フォルダを空にするまでこのマシンには残ります。いつでも取り消せます':
    'Items leave the cloud but stay on this machine until you empty the quarantine folder. You can undo at any time',
  '取り消しますか？': 'Undo?', '元に戻す': 'Undo', 'プランを削除しますか？': 'Delete this plan?',
  'プランのファイルを消します。ファイル自体には何もしません。': 'Deletes the plan file. Your files are not touched.',
  '削除する': 'Delete', '反映せずに同期を再開しますか？': 'Restart the sync without sending the deletions?',
  '削除をクラウドに反映しないまま、常駐の同期を再開します。': 'Restarts the background sync without sending the deletions to the cloud.',
  '大量削除のままなら、同期クライアントはまた止まります。状況を確かめた上で選んでください。': 'If the big deletion is still pending, the sync client will stop again. Check the situation first.',
  '再開する': 'Restart', '削除をクラウドに反映できず、常駐の同期を止めたままです。': 'The deletions could not be sent to the cloud, so the background sync is still stopped.',
  '削除の反映を再試行': 'Retry sending deletions', '反映せずに同期を再開…': 'Restart sync without sending them…',
  '常駐の同期が止まったままです': 'The background sync is still stopped', 'プランを開いて再試行する': 'Open the plan to retry',
  'OK': 'OK', '隔離済み': 'Quarantined', '元に戻した': 'Restored',

  // --- ファイル ---
  'ファイルを選ぶと、ここにプレビュー・タグ・履歴を表示します。': 'Pick a file to see its preview, tags and history here.',
  '名前で絞り込む': 'Filter by name', '過去の時点を表示中（読み取りのみ）': 'Showing a past snapshot (read-only)',
  'このフォルダのタグ:': 'Tags on this folder:', 'タグなし': 'No tags', 'このフォルダにタグを付ける（配下に継承）': 'Tag this folder (inherited by its contents)',
  '選んだものに付けるタグ（例: 種別:請求書）': 'Tag for the selection (e.g. type:invoice)', '選んだものに付ける': 'Tag selection',
  '名前を変える…': 'Rename…', '削除…': 'Delete…', '移動…': 'Move…', 'フォルダを作る…': 'New folder…', '移動しています。': 'Moving.',
  '移動するものを選んでください': 'Select items to move', '移動する': 'Move', '{n} 件を移動しますか？': 'Move {n} items?',
  '移動先: {dest}': 'Destination: {dest}', '移動先のフォルダ（/ でルート直下）': 'Destination folder (/ for the top)',
  'まだ無いフォルダを入れると、作ってから移します。一覧の行をフォルダの行やパンくずへドラッグしても移せます。':
    'A folder that does not exist yet is created first. You can also drag rows onto a folder row or the breadcrumbs.',
  '新しいフォルダの名前': 'Name of the new folder', 'フォルダを作る': 'New folder', '作る': 'Create', 'フォルダを作りました: {path}': 'Created folder: {path}', 'Delete キーでも削除できます': 'The Delete key also deletes', '受け皿': 'Inbox', '今は無い': 'Gone now',
  'タグを付ける': 'Add a tag', 'タグを外す': 'Remove tag', '同じ内容のファイル': 'Identical files', '版の履歴': 'Version history',
  '整理の提案': 'Suggestion', '隣に復元…': 'Restore beside…', '過去の版を復元しますか？': 'Restore this version?', '復元する': 'Restore',
  'この種類はプレビューできません。': 'No preview for this type.', 'タグの名前を入れてください': 'Enter a tag name',
  'ファイルかフォルダを選んでください': 'Select files or folders', '名前を変えるものを1つだけ選んでください': 'Select exactly one item to rename',
  '削除するものを選んでください': 'Select items to delete', 'ファイルの名前を変える': 'Rename file', 'フォルダの名前を変える': 'Rename folder',
  '名前を変える': 'Rename', '提案の名前を使う': 'Use the suggested name', '拡張子も含めて入力してください。': 'Include the extension.',
  'フォルダの中のタグとカタログの記録も新しい名前に追従します。': 'Tags and catalog records inside the folder follow the new name.',
  '実行の前後にスナップショットを撮り、プランの画面から取り消せます。': 'Snapshots are taken before and after, and you can undo from the plan page.',
  'まだ提案がありません（詳細の欄の「整理の提案を出す」で作れます）': 'No suggestion yet (ask for one in the details panel)',
  '完全には消さず、隔離フォルダへ移します。同期しているクラウドからは消えますが、このマシンには隔離フォルダを空にするまで残り、プランの画面から元に戻せます。':
    'Nothing is deleted for good: items go to the quarantine folder. They leave the synced cloud but stay on this machine until you empty the quarantine folder, and you can restore them from the plan page.',
  '中身の多いフォルダは、同期クライアントの大量削除の安全装置で同期が止まらないよう、同期を一時停止してから反映します。':
    'For folders with many items, the sync is paused while the deletion is sent to the cloud, so the sync client’s big-delete guard does not stop it.',
  '/（中身ごと）': '/ (with contents)', '名前を変えています。': 'Renaming.', '隔離フォルダへ移しています。': 'Moving to quarantine.',
  '取り消しは': 'To undo, open', 'プランの画面': 'the plan page', 'からできます。': '.',

  // --- タグ ---
  'まだタグがありません。「ファイル」の画面で、ファイルやフォルダに付けられます。': 'No tags yet. Add them to files and folders on the Files page.',
  'フォルダに付いたものは、その配下のすべてが対象です。': 'A tag on a folder applies to everything under it.',
  '見つからない': 'Not found',

  // --- 整理 ---
  '受け皿のフォルダを調べています…': 'Looking through the inboxes…', '名前やフォルダで絞り込む': 'Filter by name or folder',
  '選ぶと自動で提案': 'Suggest on select', '次の2件を先読み': 'Read the next two ahead', '採用したものを隠す': 'Hide accepted',
  'バックグラウンドでまとめて作ります（時間がかかります）': 'Build them all in the background (slow)',
  '左の一覧からファイルを選ぶと、プレビューと提案（名前・移動先・タグ）を表示します。↑↓ か j / k で移動、名前の欄で Enter を押すと採用して次へ進みます。':
    'Pick a file on the left to see a preview and a suggestion (name, folder, tags). Move with ↑↓ or j / k; press Enter in the name field to accept and go to the next.',
  'ファイルを選ぶと、モデルが内容を読んで名前・移動先・タグを提案します。採用したものは採用リストにたまり、まとめて実行できます。':
    'Pick a file and a model reads it and suggests a name, a folder and tags. Accepted suggestions collect in the accept list, which runs in one go.',
  '採用リスト': 'Accept list', '提案あり': 'Suggested', '作成中': 'Working', '重複': 'Duplicate',
  '確認して実行…': 'Review and run…', 'プランとして保存': 'Save as a plan', '空にする': 'Clear',
  '提案を読み込み中…': 'Loading suggestion…', 'まだ提案がありません。': 'No suggestion yet.', '提案を出す': 'Suggest',
  'カタログにまだありません。ルートを走査してから選んでください。': 'Not in the catalog yet. Scan the root first.',
  '新しい名前': 'New name', '移動先': 'Destination', '過去の例': 'Past decision', '新しいフォルダ': 'New folder',
  'その他のフォルダ…': 'Another folder…', 'フォルダのパスを入力（候補が出ます）': 'Type a folder path (suggestions appear)',
  '既存のタグ': 'Existing tag', '新しいタグ': 'New tag', '新規': 'New', '却下（次から提案しにくくなる）': 'Reject (suggested less from now on)',
  '自分でタグを付ける': 'Add your own tag', '採用リストに入れる': 'Add to accept list', 'Enter でも採用できます': 'Enter also accepts',
  '作り直す': 'Redo', '作り直しています…': 'Redoing…', '日付は更新日から（書類の中に見つからなかった）': 'Date taken from the file’s modification time (none found in the document)',
  '名前を入れてください': 'Enter a name', '名前も場所も変わりません': 'Neither the name nor the folder changes',
  '同じ内容のファイルが既にあります:': 'Identical files already exist:', '採用リストは「整理」の画面からまとめて実行できます': 'Run the accept list from the Inbox page',
  '移動先に同じ名前があるもの・選んだ後に変わったものは飛ばします。実行の前後にスナップショットを撮り、プランの画面から取り消せます。':
    'Items whose destination already exists, or that changed after you picked them, are skipped. Snapshots are taken before and after, and you can undo from the plan page.',
  'モデル（☁ はクラウドのモデル。ファイルの内容がクラウドに送られる）': 'Model (☁ = cloud model; file contents are sent to the cloud)',

  // --- 配置・並べ替え ---
  'ドラッグで幅を変える（ダブルクリックで元に戻す）': 'Drag to resize (double-click to reset)', '押すと並べ替え': 'Click to sort',
  '並べ替え': 'Sort', 'フォルダ順': 'By folder', '名前順': 'By name', '新しい順': 'Newest first', '古い順': 'Oldest first',
  '大きい順': 'Largest first', '小さい順': 'Smallest first', '提案の無いものから': 'Unsuggested first', '提案のあるものから': 'Suggested first',
  'ファイル数': 'Files',

  // --- クラウド・Office ---
  'OneDrive で開く': 'Open in OneDrive', 'ブラウザ版の Office で開く': 'Open in Office for the web',
  'レイアウトどおりには表示できないので、文字と表だけを表示しています（{error}）。': 'Showing text and tables only, because the document could not be laid out ({error}).',
  'PDF に変換しています（初回は少しかかります）…': 'Converting to PDF (the first time takes a moment)…',
  'レイアウトどおり（PDF）': 'As laid out (PDF)', '文字と表だけ（速い）': 'Text and tables only (fast)',
  '表示しきれない部分は省いています': 'Some content is left out',
  '再生用に MP4 にしたものを再生しています（元のファイルはそのまま）': 'Playing a copy converted to MP4 (the original is untouched)',
  '再生用に変換できませんでした: {error}': 'Could not convert for playback: {error}',
  '再生用に作り直しています（{pct}%）…': 'Re-encoding for playback ({pct}%)…', '再生用に MP4 にしています…': 'Converting to MP4 for playback…',

  // --- タグの画面 ---
  'タグの名前を変える': 'Rename tag', '既にあるタグの名前にすると、2つのタグを1つにまとめます。': 'Using the name of an existing tag merges the two.',
  'タグを削除しますか？': 'Delete this tag?', 'タグを削除': 'Delete tag', '名前空間なし': 'No namespace',
  '検索に含める': 'Include in the search', '検索から除く': 'Exclude from the search', '当てはまるタグがありません。': 'No matching tags.',
  // --- 検索の絞り込み・保存した検索・タグの辞書・属性（0.12） ---
  '保存した検索': 'Saved searches', '属性': 'Attributes', '別名': 'Aliases', '親のタグ': 'Parent tags', '子のタグ': 'Child tags', '追加': 'Add',
  'タグ・属性': 'Tags and attributes',
  '条件を入れて「この条件を保存」を押すと、作業リストとしてここに並びます。': 'Enter some conditions and press “Save these conditions” to keep them here as a work list.',
  'この条件を保存…': 'Save these conditions…', 'この条件を保存する': 'Save these conditions', '保存する': 'Save',
  '保存した条件は、左の一覧から何度でも開けます（件数つき）。': 'Saved conditions can be opened again from the list on the left, with their counts.',
  '名前（例: 要対応の書類）': 'Name (e.g. To do)', '保存した検索を消す': 'Delete this saved search',
  '場所・更新日・サイズなど': 'Location, date, size and more', 'このフォルダの中だけ': 'Only inside this folder',
  '更新日': 'Modified', '例: 1MB': 'e.g. 1MB', '例: 1GB': 'e.g. 1GB',
  '同じ内容をまとめる': 'Group identical files', '今は無いものも含める': 'Include files that are gone',
  'この条件を外す': 'Remove this condition', '同じ内容があと {n} か所': '{n} more with the same content',
  '{when} に見えなくなりました': 'Gone since {when}',
  '{when} に見えなくなりました。フォルダを開き、「時点」で過去の日時を選ぶと、以前の版を探せます。': 'Gone since {when}. Older versions can be found by opening the folder and choosing a point in time.',
  '{via} の親': 'parent of {via}', '別名: {names}': 'aliases: {names}', '親: {names}': 'parents: {names}', '別名と親…': 'Aliases and parents…',
  'タグの辞書: {tag}': 'Tag dictionary: {tag}', '別名（例: 会社:ATID）': 'Alias (e.g. company:ATID)', '親のタグ（例: 種別:経理）': 'Parent tag (e.g. type:accounting)',
  '別名で付けても探しても、「{tag}」として扱います。既に使われている名前を別名にすると、このタグにまとめます。':
    'Tagging or searching with an alias works as “{tag}”. Making a name that is already in use an alias merges it into this tag.',
  '「{tag}」が付いたものは、親のタグで探しても見つかります。': 'Items tagged “{tag}” are also found by searching for a parent tag.',
  '対応状態・期限・金額などを属性として定義すると、ファイルやフォルダに付けて絞り込めます。':
    'Define attributes such as status, due date or amount to set them on files and folders and filter by them.',
  '属性を定義する…': 'Define an attribute…', '属性を定義する': 'Define an attribute', '定義する': 'Define', '型': 'Type', '選択肢': 'Choices',
  '名前（例: 対応状態）': 'Name (e.g. status)', '選択肢（択一のとき。例: 未対応, 対応中, 対応済み）': 'Choices, for a choice (e.g. to do, doing, done)',
  '択一は値を1つだけ持ちます（付け直すと置き換わります）。フォルダに付けた値は、中のファイルが継承します。':
    'A choice holds one value at a time (setting it again replaces it). Values set on a folder are inherited by everything inside it.',
  '択一': 'Choice', 'フラグ': 'Flag', '日付': 'Date', '数': 'Number', '文字': 'Text',
  '属性の定義を消しますか？': 'Delete this attribute?', '属性の定義を消す': 'Delete this attribute',
  '「{name}」の定義と、付いている {n} 件の値を外します。ファイル自体には何もしません。': 'This deletes “{name}” and removes its value from {n} items. The files themselves are not touched.',
  'この属性で絞り込む…': 'Filter by this attribute…', '属性で絞り込む: {name}': 'Filter by attribute: {name}', '絞り込む': 'Filter',
  '＝': '=', '以上': 'at least', '以下': 'at most', '値が付いている': 'has a value', '含む': 'contains',
  '（継承: {value}）': '(inherited: {value})', 'このフォルダの属性（配下に継承）': 'Attributes of this folder (inherited inside)',
  '属性はまだ定義されていません。「検索」の画面で定義できます。': 'No attributes are defined yet. Define them on the Search page.',
  '定義されていない属性です': 'Undefined attribute',
  // --- 移動の確認・関係（0.13） ---
  '移動の確認': 'Moves to confirm', '確認待ち（{n} 件）': 'Waiting ({n})', '移動の確認: {root}': 'Confirm moves: {root}',
  '新しく現れたファイルと同じ内容のものが、少し前に複数の場所から消えています。どれが動いてきたものかを選ぶと、そのタグ・属性・関係・版の履歴が引き継がれます。どれでもなければ「新しいファイル」を選んでください。':
    'Files with the same content as a new file disappeared from several places shortly before. Pick the one it was moved from, and its tags, attributes, relations and version history carry over. If it is none of them, choose “New file”.',
  '{size}・{when} に現れた': '{size}, appeared {when}', '移動元の候補': 'Moved from', '最後に見えた': 'Last seen', 'これが移動元': 'Moved from here',
  '新しいファイル（どれでもない）': 'New file (none of these)', '確認待ちのものはありません。': 'Nothing to confirm.',
  '結び付けました: {path}': 'Linked: {path}', '新しいファイルとして扱います: {path}': 'Treated as a new file: {path}', 'ルートの一覧に戻る': 'Back to the roots',
  '関係': 'Relations', '関係はまだありません。': 'No relations yet.', '関係を追加': 'Add relation', '関係を外す': 'Remove relation',
  '（このファイルへ）': ' (to this file)', '相手のファイル（名前の一部で候補が出ます）': 'Other file (type part of a name for suggestions)',
  '前の版': 'previous version', '派生元': 'derived from', '添付先': 'attached to', '関連': 'related',
  // --- ディレクトリの型・カード・複製（0.14） ---
  '通常': 'Normal', 'まとまり': 'Bundle', 'アプリ管理': 'App-managed', '日付分割': 'Dated', '番号付き': 'Numbered', '保管': 'Archive', '除外': 'Excluded',
  '指定した型': 'Set by you', '推定: {why}': 'Guessed: {why}', 'このフォルダの型': 'Folder type', 'このフォルダの型: ': 'Folder type: ',
  '推定に任せる': 'Let it guess', '（{label}）': '({label})', 'ディレクトリカード: ': 'Directory card: ', '（命名: {naming}）': ' (naming: {naming})',
  '何を置く場所かを書いておくと、整理の提案が移動先を選ぶときに使います。': 'Describe what belongs here; inbox suggestions use it when choosing destinations.',
  '編集…': 'Edit…', '書く…': 'Write…', 'ディレクトリカード: {path}': 'Directory card: {path}', '説明': 'Description', '命名規則': 'Naming',
  '何を置く場所か（例: 取引先ごとの請求書。発行月のフォルダに置く）': 'What belongs here (e.g. invoices by customer, in the month they were issued)',
  '命名規則（例: YYYYMMDD_相手_件名）': 'Naming (e.g. YYYYMMDD_party_subject)', 'モデルに下書きさせる': 'Let the model draft it',
  '下書きを作っています…': 'Drafting…', '下書きしました（{model}）。直してから保存してください。': 'Drafted ({model}). Edit it before saving.',
  'モデルを使えませんでした（{note}）。命名規則だけを推定しました。': 'The model is not available ({note}). Only the naming was guessed.',
  '両方を空にして保存すると、カードを外します。': 'Saving with both empty removes the card.',
  '特別な扱いなし。上のフォルダから継承した型も、ここで止まります。': 'Nothing special. A type inherited from above stops here.',
  '全体で1つのまとまり（リポジトリ・行事の写真など）。中は移動先の候補にしません。': 'One whole unit (a repository, photos of an event). Nothing inside is offered as a destination.',
  'アプリが管理するフォルダ（Vault・ライブラリなど）。中を移動・改名の候補にしません。': 'Managed by an app (a vault, a library). Nothing inside is moved or renamed.',
  '年・月などの日付で分けたフォルダ。構造の見直しで、名前の書式のずれを調べます。': 'Split by year, month or date. The structure review checks the name formats.',
  '01_xxx のような番号付きのフォルダ。番号の重複・欠番を調べます。': 'Numbered like 01_xxx. Duplicate and missing numbers are checked.',
  '受け皿。名前に関係なく「整理」の画面の対象にします。': 'An inbox: shown on the Inbox page whatever its name.',
  '完了したものの保管場所。構造の見直しの対象から外します。': 'An archive of finished things. Left out of the structure review.',
  '走査しません（キャッシュなど）。次の走査から、カタログでは消えた扱いになります。': 'Not scanned (caches and the like). From the next scan it counts as gone in the catalog.',
  '走査しないフォルダ: {list}': 'Not scanned: {list}', '{path}（{reason}）': '{path} ({reason})', '除外の型': 'excluded type', '隔離フォルダ': 'quarantine folder',
  // --- 整理の支援の残り（0.15） ---
  '構造の見直しの提案': 'Structure review',
  '人の判断が要るので、自動では何もしません。フォルダを開いて見直すか、「残す」で以後は出さないようにできます。保管・まとまり・アプリ管理の型のフォルダの中は見ていません。':
    'These need your judgement, so nothing is done automatically. Open the folder to review it, or choose “Keep” to stop seeing it. Archive, bundle and app-managed folders are not reviewed.',
  '残す…': 'Keep…', '残す': 'Keep', '「残す」と判断したもの': 'Kept', '内容': 'Details',
  '理由（例: 検証用に残す・別のバックアップが無い）': 'Reason (e.g. kept for testing, no other backup)',
  '「{path}」を残しますか？': 'Keep “{path}”?',
  '以後、整理の候補と構造の見直しに出しません（配下も含む）。レポートの「「残す」と判断したもの」から外せます。':
    'It (and everything inside it) will no longer appear in the candidates or the structure review. You can undo this under “Kept” in the report.',
  '展開済みの圧縮ファイル': 'Extracted archives', '後継版がある旧版': 'Superseded versions', '大きくて長く触れていないもの': 'Large files untouched for long',
  '直下のファイルが多すぎるフォルダ': 'Folders with too many files', '意味が重なっていそうな兄弟のフォルダ': 'Sibling folders that may overlap',
  '番号付きのフォルダの番号の重複・欠番': 'Duplicate or missing numbers', '日付のフォルダの名前の書式の混在': 'Mixed date formats',
  '子が1つだけの入れ子の連鎖': 'Chains of single subfolders', '中身がまったく同じフォルダ': 'Identical folders', '中身の種類が混ざったフォルダ': 'Folders mixing kinds of files',
  '圧縮ファイルの隣に、展開したフォルダがあるもの。中身がそろっていれば、圧縮ファイルは要りません。': 'An archive next to the folder it was extracted to. If the folder is complete, the archive is not needed.',
  '「前の版」の関係を張った旧版のうち、後継版が今もあるもの。': 'Items marked as the previous version of something that still exists.',
  '大きくて長く更新していないファイル。消すのではなく、保管先（ローカルや別のクラウド）の見直しの候補です。': 'Large files not changed for a long time: candidates for moving to other storage, not for deleting.',
  '残す理由を書いてください': 'Enter a reason for keeping it',
  // --- 確認（AI の読み取り。0.16） ---
  '確認': 'Review', '確認: {root}': 'Review: {root}', '選んでください': 'Select something first',
  '{n} 件を承認しました（タグ {tags}・属性 {attrs}）': 'Accepted {n} (tags {tags}, attributes {attrs})', '{n} 件を却下しました': 'Rejected {n}',
  '相手': 'Party', '金額': 'Amount', '期限': 'Due', '必要な対応': 'Action needed', '要約': 'Summary', '画像の種類': 'Image kind',
  '{model} が読み取り（{when}）': 'read by {model} ({when})', '承認（選んだものを付ける）': 'Accept (add what is ticked)', '却下': 'Reject',
  'モデルが書類・画像から読み取った内容です。付けたいタグと属性だけを残して承認してください（出所は「ai」と記録します）。却下したものは、次から表示しません。':
    'What the model read from documents and images. Accept to add the ticked tags and attributes (source “ai”); rejected items are not shown again.',
  'このルートは内容を外部へ送らない設定なので、手元のモデルで読み取ります。': 'This root does not send content outside, so a local model is used.',
  'まだ読み取っていないものを読み取る（新しい順に 20 件。残り {n} 件）': 'Read unread items (20 newest; {n} left)',
  '選んだものを承認': 'Accept selected', '選んだものを却下': 'Reject selected',
  '新しい書類・画像は自動で読み取ります（設定の [ai] auto）。': 'New documents and images are read automatically in the background ([ai] auto).',
  '自動では読み取りません（設定で [ai] auto = true にすると、自動で読み取ります）。': 'Nothing is read automatically (set [ai] auto = true to read in the background).',
  '読み取りを始めました。結果は「確認」の画面に出ます': 'Reading started. The result appears on the Review page',
  'この書類・画像を読み取る（種類・日付・相手・金額など）': 'Read this document or image (kind, date, party, amount…)',
  // --- 書き起こし（0.17） ---
  '書き起こし': 'Transcript', '書き起こしを始めました': 'Transcription started', '（声がありませんでした）': '(no speech)',
  '書き起こし直す': 'Transcribe again', 'もう一度書き起こす': 'Try again', '書き起こす（文字にして検索できるようにする）': 'Transcribe (make it searchable)',
  // --- スナップショットの見張り・定期レポート（0.18） ---
  'スナップショットの見張り: #{older} → #{newer} で 消えた {deleted}・変わった {changed}・増えた {added}': 'Snapshot watch: #{older} → #{newer}: {deleted} gone, {changed} changed, {added} added',
  'スナップショット #{older} → #{newer} のあいだで大きな変化: {alert}': 'Big change between snapshots #{older} and #{newer}: {alert}',
  '同期の事故やランサムウェアのおそれがあります。変化の前のスナップショットを、snapper の自動削除の対象から外して残せます。':
    'This may be a sync accident or ransomware. You can keep the snapshot from before the change out of snapper’s automatic cleanup.',
  '#{n} を残すようにしました': 'Snapshot #{n} will be kept', '#{n} を残す（自動削除しない）': 'Keep #{n} (no automatic cleanup)', '問題なし（警告を閉じる）': 'It is fine, dismiss',
  'スナップショットにだけ残る大きなファイル: {n} 件・{size}（{when} に調べた）': 'Large files only in snapshots: {n}, {size} (checked {when})',
  'スナップショットにだけ残る大きなファイルを調べる': 'Find large files that only remain in snapshots', '残っている数': 'In snapshots', '最も新しいもの': 'Newest',
  '今のツリーに無い（パスと大きさで比べて）100MB 以上のファイルです。スナップショットの保持期間を見直す材料になります。':
    'Files of 100 MB or more that are not in the current tree (by path and size): material for reviewing how long snapshots are kept.',
  '調べる': 'Check', 'スナップショットを読む': 'Reading snapshots',
  '中の本文を全文検索の索引に入れる（書き起こしも）': 'Add the text inside to the full-text index (transcripts too)', '{from} で入れない設定にしています': 'Turned off at {from}',
  // --- 検索（名前・本文・種類・タグ） ---
  '意味の近いものを探す': 'Search by meaning', '近い順': 'Rank', '文で書くと、本文の意味が近い順に並べます（ほかの条件で絞り込んだ中から 50 件まで）': 'Write a sentence to rank documents by how close their text is in meaning (up to 50, among those that match the other conditions)',
  '検索': 'Search', '名前やフォルダで探す': 'Search names and folders', '本文に含む語': 'Words in the text', 'PDF・Office・テキストの本文から探します（文字の無いスキャンは OCR で読んだもの）': 'Searches the text of PDF, Office and text files (scans without text are read by OCR)',
  '種類': 'Kind', 'すべての種類': 'All kinds', '書類（PDF・Office・テキスト）': 'Documents (PDF, Office, text)', 'Office 文書': 'Office documents',
  'テキスト': 'Text', '画像': 'Images', '動画': 'Videos', '音声': 'Audio', '圧縮ファイル': 'Archives',
  '名前・本文・種類で探すか、左の一覧からタグを選んでください。フォルダに付いたタグは、中のファイルにも効きます。':
    'Search by name, text or kind, or pick tags on the left. Tags on a folder apply to everything inside it.',
  '本文の索引: {n} 件': 'Text index: {n} files', '抽出待ち {n} 件': '{n} waiting to be read', 'OCR: 使える（{lang}）': 'OCR: available ({lang})',
  'OCR: tesseract が無いので使えません': 'OCR: unavailable (tesseract is not installed)', 'OCR: 使わない設定': 'OCR: turned off',
  'OCR を待っているスキャン {n} 件': '{n} scans waiting for OCR', '本文の抽出は停止しています（設定の [extract] enabled）': 'Reading text in the background is turned off ([extract] enabled)',
  '本文の抽出は、Web の画面（serve）が動いている間に進みます': 'The web UI (serve) reads the text in the background',
  'タグを探す': 'Find a tag',
  '左の一覧からタグを選ぶと、そのタグの付いたファイルを探します。フォルダに付いたタグは、中のファイルにも効きます。':
    'Pick tags on the left to find the files that carry them. A tag on a folder applies to everything inside it.',
  '除外:': 'Excluding:', '場所': 'Location', 'すべて含む（AND）': 'All of them (AND)', 'どれかを含む（OR）': 'Any of them (OR)', 'フォルダも出す': 'Include folders',
  '条件を消す': 'Clear', '{total} 件のうち {n} 件を表示': 'Showing {n} of {total}', '{n} 件': '{n} items',
  '「{tag}」が付いたすべてのファイル・フォルダで名前を変えます。': 'Renames “{tag}” on every file and folder that carries it.',
  '「{from}」を「{to}」に変えました（{n} 件）': 'Renamed “{from}” to “{to}” ({n})',
  '「{tag}」を、付いている {n} 件のファイル・フォルダから外します。ファイル自体には何もしません。': 'Removes “{tag}” from the {n} files and folders that carry it. The files themselves are not touched.',

  // --- 変数を含む文（t() で使う） ---
  '{h}時間{m}分': '{h} h {m} min', '{m}分{s}秒': '{m} min {s} s', '{s}秒': '{s} s',
  '同期: {state}': 'Sync: {state}',
  'プラン {id} の削除をクラウドに反映できていません。': 'The deletions of plan {id} have not reached the cloud.',
  '理由: {reason}': 'Reason: {reason}',
  '失敗しました: {title}: {error}': 'Failed: {title}: {error}', '終わりました: {title}': 'Finished: {title}',
  '速度 {rate}/秒': 'Speed {rate}/s', '残り {eta}': '{eta} left', '経過 {elapsed}': 'Elapsed {elapsed}',
  'ログ（{file}）': 'Log ({file})',
  '同期クライアント: {client}（{service}）。子が {n} 件以上のフォルダを消すときは、同期を一時停止して削除を反映してから再開します。':
    'Sync client: {client} ({service}). When a folder with {n} or more items is removed, the sync is paused, the deletion is sent to the cloud, and the sync restarts.',
  '{cat}（{n} 件、{size}）': '{cat} ({n} items, {size})',
  '中身の確認が要る候補（{n} 件）も含める': 'Include candidates that need review ({n})',
  '{n} 件・ファイル {files}・{size}': '{n} items · {files} files · {size}',
  '{n} 組・余分な容量 {waste}（上位 {top} 組を表示）': '{n} groups · {waste} wasted (top {top} shown)',
  'レポート: {root}': 'Report: {root}', '{n} 件・{size}': '{n} items · {size}',
  '選択 {sel} / {all} 件・ファイル {files}・{size}': 'Selected {sel} / {all} · {files} files · {size}',
  '実行すると、{client} の常駐の同期（{service}）を一時停止し、隔離した後に削除をクラウドへ反映してから再開します。{client} の大量削除の安全装置（{n} 件）で同期が止まることはありません。':
    'Running it pauses the background {client} sync ({service}), quarantines the items, sends the deletions to the cloud and restarts the sync. {client}’s big-delete guard ({n} items) will not stop the sync.',
  '保存できませんでした: {error}': 'Could not save: {error}', '飛ばした: {detail}': 'Skipped: {detail}', '戻せなかった: {detail}': 'Not restored: {detail}',
  '除外の選択を保存できなかったので、実行しませんでした: {error}': 'Nothing was run, because the excluded items could not be saved: {error}',
  '{on} / {all} 件・{size}': '{on} / {all} · {size}',
  '{n} 件（ファイル {files}、{size}）を隔離フォルダへ移します。削除はしません。': 'Moves {n} items ({files} files, {size}) to the quarantine folder. Nothing is deleted.',
  '隔離先: {path}': 'Quarantine: {path}', '実行の前後にスナップショットを撮ります（snapper: {config}）': 'Snapshots are taken before and after (snapper: {config})',
  '{client} の常駐の同期を一時停止し、削除をクラウドへ反映してから再開します': 'The background {client} sync is paused, the deletions are sent to the cloud, and the sync restarts',
  '隔離した {n} 件を元の場所へ戻します。元の場所に新しくできたものは上書きしません。戻したものは同期クライアントが再びアップロードします。':
    'Moves {n} quarantined items back. Anything new at the original paths is not overwritten. The sync client uploads what comes back.',
  'プラン {id}': 'Plan {id}', '取り消す（{n} 件）…': 'Undo ({n})…',
  '「{tag}」を {n} 件から外しました': 'Removed “{tag}” from {n}', '「{tag}」を {n} 件に付けました': 'Added “{tag}” to {n}',
  '{from} から継承': 'Inherited from {from}', '{n} 件を選択中': '{n} selected',
  'このファイルの整理の提案を出す（{model}）': 'Suggest for this file ({model})', '既定のモデル': 'default model',
  '（このときの場所: {path}）': '(then at: {path})', '履歴を読めません: {error}': 'Cannot read the history: {error}',
  '{when} の時点の版を、今のファイルの隣に日時付きの別名で置きます。今のファイルは上書きしません。':
    'Puts the version as of {when} next to the current file under a dated name. The current file is not overwritten.',
  '復元しました: {path}': 'Restored: {path}', 'ほか {n} 件': 'and {n} more', '{n} 件を削除しますか？': 'Delete {n} items?',
  '「{tag}」が付いたもの': 'Tagged “{tag}”', '（画像なし）': ' (no images)', '（既定）': ' (default)',
  '提案を作れませんでした: {error}': 'Could not make a suggestion: {error}', '{model} が内容を読んでいます…': '{model} is reading the file…',
  '順番待ち（{n} 番目）': 'Queued (#{n})', '（今の場所のまま）{dir}': '(stay here) {dir}', '採用リストに入れました: {name}': 'Added to the accept list: {name}',
  '参考にした過去の判断（{n} 件）': 'Past decisions used ({n})', '採用リスト {n} 件': 'Accept list: {n}',
  '{n} 件を移動・改名しますか？': 'Move or rename {n} items?', '実行を始めました（プラン {id}）': 'Started (plan {id})', '待ち {n}': 'Queued {n}',
  '整理: {root}': 'Inbox: {root}',
  '受け皿（{patterns} に一致するフォルダ）のファイル {n} 件を、フォルダの階層なしで並べています。ファイルを選ぶと、モデルが内容を読んで名前・移動先・タグを提案します。採用したものは採用リストにたまり、まとめて実行できます。':
    '{n} files in the inboxes (folders matching {patterns}), listed flat. Pick a file and a model reads it and suggests a name, a folder and tags. Accepted suggestions collect in the accept list, which runs in one go.',
  '残り {n} 件をまとめて提案': 'Suggest the remaining {n} in bulk',
  '{done} / {total}（{pct}%）': '{done} / {total} ({pct}%)',

  // --- サーバーから来る文（カテゴリ・段階・確認の結果など） ---
  'アプリのデータ': 'Application data', '作り直せる生成物': 'Rebuildable artifacts', '仮想マシンのディスク': 'VM disk images',
  'インストーラー・ディスクイメージ': 'Installers and disk images', '競合コピー・複製': 'Conflict copies', 'Office のロックファイル': 'Office lock files',
  'OS・アプリが作るゴミ': 'OS and app junk', '一時ファイル・バックアップ': 'Temporary files and backups', '空ファイル': 'Empty files', '空フォルダ': 'Empty folders',
  '整理（移動・改名）': 'Organize (move / rename)', '削除（隔離フォルダへ）': 'Delete (to quarantine)',
  '既知のアプリのデータ': 'known application data', 'キャッシュ': 'cache', '中身が空': 'empty', '中身が無い': 'empty',
  'Office が編集中に作る一時ファイル': 'temporary file Office creates while editing', 'OS やアプリが自動で作るファイル': 'created automatically by the OS or an app',
  '巨大で、同期やバックアップに向かない': 'huge and unsuited to sync or backup', '再入手できる可能性が高い': 'probably downloadable again',
  'インストーラーらしい名前か、ダウンロードフォルダにある': 'installer-like name, or in a downloads folder',
  'Linux 版 onedrive クライアントの競合コピー': 'OneDrive client for Linux conflict copy', 'pCloud の競合コピー': 'pCloud conflict copy',
  'rclone bisync の競合コピー': 'rclone bisync conflict copy', '競合コピー': 'conflict copy', '番号付きの複製': 'numbered copy', 'コピー': 'copy',
  '元のファイルと内容が同じ': 'same content as the original', '元のファイルと内容が異なる': 'content differs from the original',
  '中身の確認が必要': 'needs review', '元のファイルがある（内容は未比較）': 'the original exists (not compared yet)',
  '別のものに置き換わった': 'replaced by something else', 'プランの作成後に変更された': 'changed since the plan was made',
  '移動先に同じ名前のものがある': 'the destination already exists', '隔離先に同じ名前のものがある': 'already exists in quarantine',
  '移動先がルートの外を指している': 'the destination points outside the root',
  'ルートの外を指している': 'points outside the root', '元の場所がルートの外を指している': 'the original path points outside the root',
  '移動先に大文字・小文字だけが違う名前のものがある': 'the destination has a name that differs only in case',
  '空ではない（走査の対象外のものがある）': 'not empty (it holds items the scan skips)',
  '探す条件を入れてください': 'Enter something to search for', '種類が不正です': 'Unknown kind',
  '復元するファイルを指定してください': 'Choose a file to restore', 'ルートの外を指しています': 'Points outside the root',
  '元の場所に別のものがある': 'something else is at the original path', '隔離先に見つからない': 'not found in quarantine', '移動先に見つからない': 'not found at the destination',
  'プランで除外': 'excluded in the plan', '名前の変更': 'rename', 'ファイルブラウザから削除': 'deleted from the file browser',
  'ほかの処理の終了待ち': 'Waiting for another process',
  '走査': 'Scan', 'ハッシュ計算': 'Hashing', '大量削除の確認': 'Checking for big deletions', '実行前のスナップショット': 'Snapshot before',
  '実行後のスナップショット': 'Snapshot after', '常駐の同期を一時停止': 'Pausing the background sync', '実行（隔離・移動）': 'Applying (quarantine / move)',
  '削除をクラウドに反映': 'Sending deletions to the cloud', '隔離を空にする': 'Emptying the quarantine', '常駐の同期を再開': 'Restarting the background sync', '元に戻す ': 'Undo',
  'レポートの作成': 'Building the report', '対象の状態の記録': 'Recording the current state', '変わっていないかの確認': 'Checking for changes',
  '対象の確認': 'Finding the files', '内容の読み取りと提案': 'Reading and suggesting', '書類・画像の読み取り': 'Reading documents and images',
  // 整理の提案に付く注記（extract.py・organize.py）
  '文字を取り出せない PDF': 'no text could be extracted from the PDF', '画像（モデルに見せない設定）': 'image (not shown to the model by the settings)',
  '画像が大きすぎる': 'the image is too large', '内容を読まない種類': 'the contents of this kind of file are not read',
  '画像を読めるモデルが無いため、名前と場所から判断した': 'no model that reads images is available, so this is based on the name and location',
};

// サーバーから来る、変数を含む文（正規表現 → 英語）
const I18N_PATTERNS = [
  [/^(走査|ハッシュ計算|最新にする（走査とハッシュ計算）|自動で最新にする|プランの作成|整理の提案|実行|取り消し|隔離を空にする|書類の読み取り|書き起こし|スナップショットにだけ残るファイル|確認|削除の反映の再試行|常駐の同期の再開): (.+)$/, (m) => `${{
    '走査': 'Scan', 'ハッシュ計算': 'Hash', '最新にする（走査とハッシュ計算）': 'Refresh (scan and hash)', '自動で最新にする': 'Auto refresh',
    'プランの作成': 'Create plan', '隔離を空にする': 'Empty quarantine', '書類の読み取り': 'Read documents', '書き起こし': 'Transcribe',
    'スナップショットにだけ残るファイル': 'Files only in snapshots',
    '整理の提案': 'Inbox suggestions', '実行': 'Apply', '取り消し': 'Undo', '確認': 'Check', '削除の反映の再試行': 'Retry sending deletions',
    '常駐の同期の再開': 'Restart background sync',
  }[m[1]]}: ${m[2]}`],
  [/^([^\s。]+) が応答しないため、([^\s。]+) で代わりに処理しました$/, (m) => `${m[1]} did not respond, so ${m[2]} was used instead`],
  [/^読めない: (.+)$/, (m) => `could not be read: ${m[1]}`],
  [/^中の XML が大きすぎる: (.+)$/, (m) => `the XML inside is too large: ${m[1]}`],
  [/^(.*)（書類の日付の年・月のフォルダに置き換えた）$/s, (m) => `${m[1]} (replaced with the folder for the document's year or month)`],
  [/^(.*)（書類の日付の年・月のフォルダを新しく作る）$/s, (m) => `${m[1]} (a new folder for the document's year or month)`],
  [/^(.+) はビルドや実行で作り直せる$/, (m) => `${m[1]} can be rebuilt`],
  [/^状態を確かめられない（(.+)）$/, (m) => `could not be checked (${m[1]})`],
  [/^移動先を確かめられない（(.+)）$/, (m) => `the destination could not be checked (${m[1]})`],
  [/^ルート (.+) でほかの処理（(.+)）が動いています。終わってから、もう一度試してください$/, (m) => `Another process is working on the root ${m[1]} (${m[2]}). Try again when it has finished`],
  [/^(\S+) の複製$/, (m) => `replica of ${m[1]}`],
  [/^ルート (\S+)$/, (m) => `root ${m[1]}`],
  [/^拡張子の無いファイルが ([\d,]+) 件中 ([\d,]+) 件$/, (m) => `${m[2]} of ${m[1]} files have no extension`],
  [/^(\.\S+) は一時ファイルや自動バックアップに使われる$/, (m) => `${m[1]} is used for temporary files and automatic backups`],
  [/^端末名（(.+)）付きの競合コピー$/, (m) => `conflict copy with device name (${m[1]})`],
  [/^後継版: (.+)$/, (m) => `superseded by ${m[1]}`],
  [/^([\d,]+) 件（(\d+%)）が消えた$/, (m) => `${m[1]} (${m[2]}) gone`],
  [/^([\d,]+) 件（(\d+%)）が書き換わった$/, (m) => `${m[1]} (${m[2]}) rewritten`],
  [/^([\d,]+) 日触れていない。保管先の見直しの候補$/, (m) => `untouched for ${m[1]} days; consider other storage`],
  [/^直下にファイルが ([\d,]+) 件$/, (m) => `${m[1]} files directly inside`],
];

const I18N_JA_CHARS = /[぀-ヿ一-鿿]/;
// 利用者のデータ（ファイル名・パス・タグ・ログ）は訳さない
const I18N_SKIP = '[translate="no"], .path, .mono, .crumbs, .chip, pre, script, style, textarea';

const i18n = {
  lang: 'ja',
  locale: 'ja-JP',
  /** 保存した言語、無ければブラウザの言語（日本語以外は英語）。 */
  detect() {
    let saved = null;
    try { saved = localStorage.getItem('tag-keeper-lang'); } catch { /* 使えなくても動く */ }
    if (saved === 'ja' || saved === 'en') return saved;
    const langs = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || 'ja'];
    return langs[0].toLowerCase().startsWith('ja') ? 'ja' : 'en';
  },
  set(lang, remember = true) {
    this.lang = lang;
    this.locale = lang === 'ja' ? 'ja-JP' : 'en-US';
    document.documentElement.lang = lang;
    if (remember) { try { localStorage.setItem('tag-keeper-lang', lang); } catch { /* 使えなくても動く */ } }
    translateTree(document.body);
  },
};

/** 文を訳して、{name} に値を入れる（日本語ならそのまま入れる）。 */
function t(text, params = {}) {
  let src = i18n.lang === 'ja' ? text : (I18N_EN[text] ?? text);
  // 英語では、数が 1 のときに単数形にする（「1 items」にしない）
  if (i18n.lang !== 'ja') {
    src = src.replace(/\{(\w+)\} ((?:quarantined )?(?:item|file|group|day|error|scan))s\b/g, (all, k, noun) => (String(params[k]) === '1' ? `{${k}} ${noun}` : all));
  }
  return src.replace(/\{(\w+)\}/g, (all, k) => (k in params ? String(params[k]) : all));
}

/** 表示されたテキスト1つを英語にする（辞書・正規表現・文ごと・「前置き: 値」の順に試す）。 */
function translateString(s) {
  // 日本語の画面では訳さない（ジョブの題名やカテゴリなど、サーバーからの文を直接渡す呼び出し元があるため）
  if (i18n.lang === 'ja' || !I18N_JA_CHARS.test(s)) return s;
  const lead = s.match(/^\s*/)[0];
  const tail = s.match(/\s*$/)[0];
  const core = s.trim();
  if (core in I18N_EN) return lead + I18N_EN[core] + tail;
  for (const [re, fn] of I18N_PATTERNS) {
    const m = core.match(re);
    if (m) return lead + fn(m) + tail;
  }
  // 「理由。補足」のように句点でつながった文は、文ごとに訳す
  if (core.includes('。')) {
    const parts = core.split('。').filter(Boolean).map((p) => translateString(p));
    if (parts.some((p) => !I18N_JA_CHARS.test(p))) return lead + parts.join('. ') + tail;
  }
  // 「ありません: パス」のような前置きつきのメッセージは、前置きだけを訳す
  const colon = core.indexOf(': ');
  if (colon > 0 && core.slice(0, colon) in I18N_EN) return lead + I18N_EN[core.slice(0, colon)] + core.slice(colon) + tail;
  return s;
}

const i18nOriginal = new WeakMap();

// 訳さない部分の中でも、札（.badge）は固定の文なので訳す（ファイル名の横の「受け皿」「今は無い」など）
const I18N_ALWAYS = '.badge';

function translateTextNode(node) {
  const parent = node.parentElement;
  if (!parent || (parent.closest(I18N_SKIP) && !parent.closest(I18N_ALWAYS))) return;
  const rec = i18nOriginal.get(node);
  const src = rec && node.data === rec.out ? rec.src : node.data;
  const out = i18n.lang === 'ja' ? src : translateString(src);
  i18nOriginal.set(node, { src, out });
  if (node.data !== out) node.data = out;
}

function translateAttrs(el) {
  if (el.closest(I18N_SKIP)) return;
  for (const name of ['placeholder', 'title', 'aria-label']) {
    if (!el.hasAttribute(name)) continue;
    const key = `i18n${name.replace('-', '')}`;
    const cur = el.getAttribute(name);
    if (el.dataset[key] === undefined || cur !== el.dataset[`${key}Out`]) el.dataset[key] = cur;
    const out = i18n.lang === 'ja' ? el.dataset[key] : translateString(el.dataset[key]);
    el.dataset[`${key}Out`] = out;
    if (cur !== out) el.setAttribute(name, out);
  }
}

/** 要素の配下のテキストと属性を、今の言語にそろえる。 */
function translateTree(root) {
  if (!root) return;
  if (root.nodeType === Node.TEXT_NODE) { translateTextNode(root); return; }
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  translateAttrs(root);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (n.nodeType === Node.TEXT_NODE) translateTextNode(n);
    else translateAttrs(n);
  }
}

// 画面が描き変わるたびに、増えた部分だけを訳す
const i18nObserver = new MutationObserver((mutations) => {
  if (i18n.lang === 'ja') return;
  for (const m of mutations) {
    if (m.type === 'childList') m.addedNodes.forEach((n) => translateTree(n));
    else if (m.type === 'characterData') translateTextNode(m.target);
    else if (m.type === 'attributes') translateAttrs(m.target);
  }
});

i18n.lang = i18n.detect();
i18n.locale = i18n.lang === 'ja' ? 'ja-JP' : 'en-US';
document.documentElement.lang = i18n.lang;
window.addEventListener('DOMContentLoaded', () => {
  translateTree(document.body);
  i18nObserver.observe(document.body, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['placeholder', 'title', 'aria-label'] });
});

// ---------- テーマ（OS に合わせる・ライト・ダーク） ----------

const theme = {
  modes: ['auto', 'light', 'dark'],
  current() { try { return localStorage.getItem('tag-keeper-theme') || 'auto'; } catch { return 'auto'; } },
  apply(mode) {
    if (mode === 'auto') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = mode;
    try { localStorage.setItem('tag-keeper-theme', mode); } catch { /* 使えなくても動く */ }
  },
};
theme.apply(theme.current());
