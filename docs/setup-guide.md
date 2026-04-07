# 使用教程：通过 Charles 获取微信公众号 Cookie

## 第一步：安装 Charles Proxy

Charles Proxy 是一款强大的网络代理工具，能够帮助我们截获和分析 HTTP/HTTPS 流量。

1. 访问 [Charles Proxy 官网](https://www.charlesproxy.com/)
2. 下载 macOS 版本
3. 安装完毕后启动 Charles
4. 使用免费 30 天试用版本即可（足以获取 Cookie）

## 第二步：安装并信任 Charles 根证书

为了能够拦截 HTTPS 流量，需要在系统中安装并信任 Charles 的根证书。

1. 打开 Charles → **Help** 菜单 → **SSL Proxying** → **Install Charles Root Certificate**
2. 钥匙串访问（Keychain Access）应用会自动打开
3. 在登录钥匙串中找到 **Charles Proxy CA** 证书
4. 双击打开证书详情窗口
5. 展开 **Trust** 部分，找到 **"When using this certificate"** 下拉菜单
6. 将其设置为 **"Always Trust"**（始终信任）
7. 关闭窗口时会提示输入 macOS 密码，输入后确认
8. 关闭钥匙串窗口

## 第三步：配置 SSL 代理

1. 打开 Charles → **Proxy** 菜单 → **SSL Proxying Settings**
2. 点击 **Add** 按钮添加新规则
3. 在弹出窗口中填入：
   - **Host**: `*.weixin.qq.com`
   - **Port**: `443`
4. 点击 **OK** 确认

## 第四步：启用 macOS 系统代理

1. 打开 Charles → **Proxy** 菜单 → 勾选 **macOS Proxy**
2. 验证设置：打开 **系统偏好设置** → **网络** → **高级** → **代理** 标签页
3. 应该能看到 Charles 代理已启用（地址: 127.0.0.1:8888）

## 第五步：在微信中触发请求

1. 启动微信 Mac 版
2. 打开任意公众号 → 点击公众号名称 → **查看历史消息**
3. 向下滚动，加载更多文章
4. 观察 Charles 窗口，应该能看到来自 `mp.weixin.qq.com` 的请求

## 第六步：复制 Cookie

1. 在 Charles 左侧面板中找到并点击 `mp.weixin.qq.com`
2. 在右侧列表中寻找请求地址为 `/mp/profile_ext`（请求类型为 `getmsg`）
3. 点击该请求 → 右侧面板切换到 **Request** 标签页
4. 在 **Headers** 部分找到 **Cookie:** 头信息
5. 右键点击 Cookie 值 → **Copy Value**
6. 将复制的内容粘贴到工具的 "Cookie" 字段中

## 第七步：获取 __biz

`__biz` 参数会从公众号的文章链接中自动提取，只需在工具中粘贴任意该公众号的文章链接即可。

## 常见问题

**Q: Charles 显示 "SSL handshake failed" 错误**

A: 说明证书未被正确信任。请重复第二步，确保在钥匙串中正确设置了 "Always Trust"。

**Q: 看不到 profile_ext 请求**

A: 检查以下几点：
- 确认已启用 macOS Proxy（第四步）
- 尝试完全退出 Charles 并重启
- 同时重启微信应用
- 重新操作：打开公众号 → 查看历史消息 → 滚动加载

**Q: Cookie 多久会过期？**

A: 通常会保持有效数天到数周，具体取决于使用频率和微信的 Session 管理策略。如果工具提示 "Cookie 已过期"，只需重复第五、六步重新获取最新的 Cookie 即可。

**Q: Charles 无法抓取微信的数据包（可能是证书锁定）**

A: 某些版本的微信 Mac 应用会进行证书验证。备用方案：
1. 使用 Safari 浏览器访问 `mp.weixin.qq.com`
2. 登录微信网页版
3. 在浏览器中浏览目标公众号的内容
4. Charles 可以正常拦截浏览器的 HTTPS 流量
5. 按照第六步复制 Cookie 即可
