# 微信公众号文章导出工具

一个基于 Flask + Playwright 的本地工具，用来抓取微信公众号文章，并导出为 Markdown 或 PDF 文件。

当前版本的核心思路是：

- 通过 Playwright 打开微信公众平台登录页
- 使用扫码登录拿到真实登录态
- 调用公众平台接口搜索公众号、拉取文章列表
- 逐篇抓取文章正文、互动数据和评论
- 将内容保存到本地 `output/` 目录

适合想把公众号文章沉淀到本地知识库、Obsidian、Git 仓库或其他 Markdown 工作流中的场景。

## 当前能力

- 扫码登录微信公众平台
- 按公众号名称搜索账号
- 选择时间范围批量导出文章
- 导出单篇公众号文章
- 自动抓取文章标题、作者、日期、正文
- 尝试抓取阅读数、点赞数、评论数和评论内容
- 将每篇文章保存为独立 Markdown 或 PDF 文件
- 在网页界面查看任务进度、暂停、继续和取消批量任务
- 在网页界面选择导出格式（Markdown / PDF）

## 项目结构

```text
app/
  auth.py              Playwright 登录态与已认证请求管理
  crawler.py           公众号搜索、文章列表拉取、正文与评论抓取
  converter.py         Markdown / PDF 导出转换与保存
  main.py              Flask Web 服务与 API
  templates/index.html 前端页面
docs/
  setup-guide.md       早期 Charles 抓包方案说明
setup.sh               初始化虚拟环境、依赖与 Playwright 浏览器
start.sh               启动本地服务
output/                导出结果目录（已被 git 忽略）
```

## 运行方式

要求：

- Python 3.8+
- macOS 或其他支持 Playwright Chromium 的环境

首次运行前需要安装的依赖：

- Python 包：见 [`requirements.txt`](/Users/haitao/Documents/wechat_gongzhonghao/requirements.txt)
- Playwright Chromium 浏览器：由 `setup.sh` 自动安装

初始化：

```bash
./setup.sh
```

启动：

```bash
./start.sh
```

如果 `5000` 端口被占用，可以自定义端口：

```bash
PORT=5001 ./start.sh
```

启动后会自动打开浏览器，默认访问：

[http://127.0.0.1:5000](http://127.0.0.1:5000)

## 使用流程

1. 打开首页后先扫码登录微信公众平台
2. 搜索目标公众号并选择账号
3. 选择时间范围
4. 发起批量导出，或直接输入文章链接导出单篇
5. 选择导出格式（Markdown 或 PDF）
6. 导出的文件会保存到 `output/` 下对应目录

## 导出格式

支持两种导出格式：

- `Markdown`：适合知识库、Obsidian、Git 仓库二次整理
- `PDF`：基于浏览器渲染导出，尽量保留公众号图文内容流和图片位置

Markdown 导出内容包含：

- YAML frontmatter
- 标题
- 正文 Markdown
- 评论区（如可获取）

Markdown / PDF 文件名格式大致为：

```text
YYYY-MM-DD-文章标题.md
YYYY-MM-DD-文章标题.pdf
```

## 依赖说明

主要依赖：

- `flask`
- `requests`
- `beautifulsoup4`
- `markdownify`
- `lxml`
- `playwright`

`setup.sh` 会自动安装 Python 依赖，并执行：

```bash
playwright install chromium
```

如果你只想手动安装，等价步骤是：

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## 说明与限制

- 这是一个本地运行工具，不是部署到云端的服务
- 对微信公众平台接口和页面结构有依赖，平台变动后可能需要调整
- 评论、阅读数、点赞数等数据不保证所有文章都能稳定获取
- 批量抓取内置了随机等待、重试和限速退避，但仍可能触发平台限制
- 需要你拥有可登录微信公众平台的账号
- PDF 导出依赖浏览器渲染，复杂文章的视觉效果会尽量接近原文，但不承诺逐像素还原微信页面

## 关于 `docs/setup-guide.md`

仓库里的 [docs/setup-guide.md](/Users/haitao/Documents/wechat_gongzhonghao/docs/setup-guide.md) 是项目早期基于 Charles 抓包获取 Cookie 的方案说明。

当前代码主流程已经切换为：

- Playwright 扫码登录
- 复用浏览器上下文中的登录态发起请求

因此现在更推荐直接使用扫码登录流程。
