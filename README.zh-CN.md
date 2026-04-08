<div align="center">

# 微信公众号文章导出工具

一个基于 Flask + Playwright 的本地工具，用来抓取微信公众号文章，并导出为 Markdown 或 PDF 文件，支持扫码登录、批量导出和本地网页操作界面。

中文 | [English](./README.md)

![Python](https://img.shields.io/badge/Python-3.8%2B-blue)
![Flask](https://img.shields.io/badge/Flask-3.0-lightgrey)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-green)
![Platform](https://img.shields.io/badge/Platform-macOS%20%7C%20Chromium-lightgrey)

</div>

## 功能特性

- 扫码登录微信公众平台
- 按公众号名称搜索账号
- 按时间范围批量导出文章
- 通过文章链接导出单篇内容
- 支持导出为 Markdown 或 PDF
- 尝试抓取文章元信息、互动数据和评论
- 在网页界面中暂停、继续或取消批量任务

## 界面说明

- 本地 Web UI：登录、搜索公众号、发起导出都在浏览器内完成
- 导出格式：Markdown 适合二次编辑，PDF 适合阅读和归档

## 快速开始

### 环境要求

- Python 3.8+
- macOS 或其他支持 Playwright Chromium 的环境

### 安装依赖

```bash
./setup.sh
```

这个脚本会自动：

- 创建本地 `venv`
- 安装 `requirements.txt` 中的 Python 依赖
- 安装 Playwright Chromium 浏览器

### 启动

```bash
./start.sh
```

如果 `5000` 端口已被占用，可以指定端口：

```bash
PORT=5001 ./start.sh
```

启动后会自动打开浏览器，默认地址为：

[http://127.0.0.1:5000](http://127.0.0.1:5000)

## 使用流程

1. 打开首页后扫码登录微信公众平台。
2. 搜索目标公众号并选择账号。
3. 选择时间范围。
4. 导出单篇文章，或发起批量导出。
5. 选择输出格式：`Markdown` 或 `PDF`。
6. 在 `output/` 目录中查看导出结果。

## 导出格式

### Markdown

适合知识库、Obsidian、Git 仓库等需要继续整理和编辑的场景。

包含：

- YAML frontmatter
- 标题
- Markdown 正文
- 可获取时附带评论区

### PDF

基于浏览器渲染导出，尽量保留公众号文章内容流和图片位置。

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

## 手动安装方式

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## 说明

- 这是一个本地运行工具，不是云端服务。
- 项目依赖微信公众平台接口和页面结构，平台变动后可能需要跟进调整。
- 评论、阅读数、点赞数等数据属于尽力获取，不保证始终可用。
- 批量抓取已包含重试和限速退避逻辑，但仍可能触发平台限制。
- PDF 导出会尽量接近原文视觉效果，但不承诺逐像素还原微信页面。

## 旧版 Cookie 方案

[`docs/setup-guide.md`](./docs/setup-guide.md) 记录的是早期基于 Charles Proxy 抓取 Cookie 的流程。

当前更推荐的主流程是：

- Playwright 扫码登录
- 直接复用浏览器会话发起已认证请求
