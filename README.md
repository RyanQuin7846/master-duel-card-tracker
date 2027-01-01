# MD 持有卡记录 · MD Card Tracker

识别《游戏王 Master Duel》里你持有的 UR 和 SR，记录成可搜索、可导出的收藏，再按上位卡组的投入率告诉你哪些可以分解。

Windows 桌面程序，界面有中文、日本語、English。[English](#english) · [日本語](#日本語)

## 能做什么

- **自动录制**：自动滚动卡组编辑页的卡片列表，截屏识别卡名、张数、版本（原画、异画、超框）和加工（普卡/闪卡/皇家）。
- **自动确认**：拿不准的卡会点开，读左侧详情栏。没有问题就自动保存，列出这次的变化，可以撤销。
- **分解建议**：对照近 90 天上位卡组的投入率，并核对游戏实际允许分解的张数。
- **导出**：CSV（可用 Excel 打开）、JSON、Markdown。

## 使用前请知道

- 非官方工具，与 KONAMI、YGOPro、YGOPro3、Master Duel Meta 均无关。
- 只截取游戏窗口画面，不读取游戏内存，不改游戏文件，也不碰分解和生成按钮。
- 自动滚动和点卡会向游戏发送鼠标操作（不按键）。是否符合游戏条款由你自行判断，两项都能关掉；都关掉就不向游戏发送任何输入。
- 识别在本机完成，不会上传你的收藏。只有下载卡片数据和投入率时才联网。
- 本程序不自带卡图和卡名。首次启动从 [YGOPro3 的公开资源包](https://github.com/jwyxym/YGOPro3/releases/tag/assets-latest) 下载约 190 MB，支持断点续传；装过 YGOPro 或 YGOPro3 就直接读取，不用下载。
- 中文名是 YGOPro 译名，可能与官方简中不同。

## 使用

需要 64 位 Windows 10/11。首次启动要联网，或者本机装有带卡图的 YGOPro。

1. 解压发布包，双击 `MDCardTracker.exe`。没装 YGOPro 时会自动下载卡片数据，只需一次。
2. 在游戏里打开卡组编辑，筛选出已持有的 UR 和 SR。
3. 点“开始录制”，切回游戏。约 1 秒后先回到列表最顶端，再自动往下滚：读清一屏才滚下一屏，接不上会自己往回滚。
   把鼠标移出卡片列表或切走窗口就暂停，移回去或切回来继续。
4. 滚到底会响一声。没有漏行、也没有拿不准的卡，就自动保存，并在“结果”页列出这次的变化；否则在那里看一下没确认的卡，再保存。

取消勾选“自动滚动”可以自己从列表最顶端开始滚：每次 3～4 行，停半秒左右，到底后点“停止并识别结果”。

收藏里有、这次却没出现的卡不会自动移除，“结果”页会列出来让你选。中途停下的录制只更新录到的卡。
想在游戏里核对某张卡，就右键点它的卡名或卡图，选日文名、中文名或英文名复制，再粘贴到游戏的搜索框。
“撤销这次保存”会回到最近一次保存之前，只能退一步，保存后手动改过的张数也会撤回。
还有没确认的卡时关闭程序，这次录制的内容会丢失。

界面有中文、日本語、English 三种语言，首次启动跟随 Windows，之后在右上角切换。卡名也跟着语言显示，搜索时三种语言的卡名都能用。

翻译都在 `mdtool/static/i18n.json`，中文原文是键。改了界面文字却没补翻译，测试会报错。

## 卡图版本

同一张卡分成原画、异画、超框三种，和游戏的筛选一致（超框在日文版叫「オーバーフレーム」）。超框靠卡图判断：画盖过左右边框的就算，不需要维护名单。结果存在 `data/overframe.json`，卡图更新后自动重算。

超框的画会盖住边框，从列表里看不出加工。自动滚动录制时，工具会点开这些卡，以及卡名、张数或加工拿不准的卡，读左侧详情栏。取消勾选“点开拿不准的卡确认”就不点，改为自己确认。

界面仿照游戏的卡组编辑，全部用 CSS 画成，没有使用游戏素材。

## 更新数据

“数据”页集中管理两样东西：

- 卡名和卡图：启动时检查有没有新版，只提示，不自动下载。用自己的 YGOPro 文件夹时，请在 YGOPro 里更新。
- 卡片投入率：超过 7 天会在打开“分解建议”时自动同步，失败就继续用旧数据。

“全部更新”会先更新卡片数据，再同步投入率，这样新卡不会漏掉。不想自动联网可以在页面上关掉。

## 分解建议

打开“分解建议”时，如果投入率超过 7 天，会自动从 masterduelmeta.com 下载近 90 天的上位卡组，算出每张卡的投入率（有多少比例的卡组带了它）。不会上传你的收藏。

- 计入合计：超过 3 张的、90 天内没人用的、没有卡组带到那么多张的。
- 只列出不计入：投入率低于 0.5% 的冷门卡、异画版、实装不到 60 天的新卡。
- 预组和赠送的卡不能分解，要用“核对可分解数量”从游戏左侧详情栏读取：
  - **自动核对**：先回到列表最顶端，再在卡片列表里逐张左键点选建议分解的卡。只在列表范围内点，不碰分解和生成按钮；卡组张数一变、列表消失或连续读不到就停下。
  - **我自己点，工具只读**：不向游戏发送任何输入。
  - 也可以在表格里手动填。收藏张数变化后，旧的核对结果自动作废。
- 不想分解的卡点“保留”。工具只给建议，分解要在游戏里自己操作。

## 导出

“收藏”页可以导出三种格式，每种都包含全部收藏，不受搜索和筛选影响：

- **CSV**：Excel 可以直接打开，表头跟随界面语言。
- **JSON**：给其他程序用，键名固定为英文，不随界面语言变。`basic`、`shiny`、`royal` 对应普卡、闪卡、皇家；`kind` 是 `normal`、`alt` 或 `over`（原画、异画、超框）；还没区分版本的卡，`arts` 为空。
- **Markdown**：一张表格，方便贴到笔记或 GitHub。

## 限制

- 如果游戏以管理员身份运行，本工具也要以管理员身份运行，滚轮才有效。
- 画面需为 16:9。实机录制在 1280×720 窗口和 2560×1440 上验证过；1920×1080 只用放大的截图测过。
- 张数 9 没有真实样本，8 只有两张，设计上会标为存疑。10 张以上列表里只显示“9+”，要点开卡片才能读到准确张数。更正并保存后，工具会记住这个样本。
- 普卡/闪卡/皇家按卡框边线识别：195 张已核对的 UR 做交叉检验，对 194 张。看不准的会标“加工存疑”。SR 没有单独检验。
- R 和 N 不记录。连续几屏都没有 UR 和 SR 时，自动滚动会停下。
- “原画”指 YGOPro3 里卡号最基本的那张图。
- 超框卡的加工在实机录制过一次，8 张全部正确，样本还很少。

## 文件

- `data/collection.db`：收藏；每次保存前会备份为 `collection.db.bak`
- `mdtool/models/`：张数、加工、详情栏数字的识别数据
- `data/digits_learned.npz`：你更正后学到的样本
- `data/meta.json`：同步下来的投入率
- `data/index.npz`：卡图索引，YGOPro3 更新卡图后自动重建

## 开发

需要 [uv](https://docs.astral.sh/uv/)。源码版双击 `start.bat`，在浏览器里使用。

```powershell
uv run python -m mdtool.gui
uv run python packaging/build.py
uv run pytest
uv run python -m mdtool --replay <截图文件夹>
```

测试需要本机的 YGOPro3（用环境变量 `YGOPRO3` 指定文件夹）。游戏截图不放进仓库，缺少时相关测试会自动跳过。

## 致谢

- 卡图和卡片数据库：[YGOPro3](https://github.com/jwyxym/YGOPro3)
- 投入率：[Master Duel Meta](https://www.masterduelmeta.com/)

## 许可证

代码以 [MIT 许可证](LICENSE) 发布：可以自由使用、修改和再分发，保留版权和许可声明即可，不提供任何担保。

许可证只适用于本项目自己的代码。卡图和卡名的版权归各自权利人，本仓库不包含它们；发布包里的第三方组件各有许可证，见其中的 `THIRD-PARTY-LICENSES.txt`。

## English

A Windows app that records the UR and SR cards you own in Yu-Gi-Oh! Master Duel by reading the screen, and suggests which ones you can dismantle based on how often top decks use them.

1. Start `MDCardTracker.exe`. On first start it downloads card pictures and names (about 190 MB), or reads an existing YGOPro installation.
2. In the game, open the deck editor, and filter for the UR and SR cards you own.
3. Press **Start recording**. The app goes to the top of the list, scrolls down, clicks unclear cards to read the detail panel, and saves the result when nothing is left in doubt. You see what changed and can undo the save.

Collections can be exported as CSV, JSON or Markdown. The app does not read game memory or change game files, but scrolling and clicking do send mouse input to the game; judge for yourself whether its terms allow that, or turn both off. The game must run at 16:9. Unofficial, not connected with KONAMI.

## 日本語

遊戯王マスターデュエルで所持している UR と SR を画面から読み取って記録し、上位デッキの採用率をもとに分解候補を示す Windows アプリです。

1. `MDCardTracker.exe` を起動します。初回はカード画像とカード名（約 190 MB）をダウンロードします。YGOPro があれば、そのデータを読み込みます。
2. ゲームでデッキ編集を開き、所持している UR と SR に絞り込みます。
3. 「記録を開始」を押すと、リストの一番上に戻ってから自動でスクロールし、はっきりしないカードはクリックして詳細欄を読み取ります。問題がなければ自動で保存します。変化の一覧を確認でき、保存の取り消しもできます。

所持カードは CSV、JSON、Markdown で書き出せます。ゲームのメモリは読み取らず、ファイルも変更しませんが、スクロールとクリックではゲームにマウス操作を送ります。利用規約に反しないかはご自身で判断してください。どちらもオフにできます。画面は 16:9 に対応しています。非公式ツールで、KONAMI とは関係ありません。
