# zhxARRICOMPANION2DI

把 ARRI 的 *The ARRI Companion to Digital Intermediate* 抓成一套可离线浏览的静态站点，并清理掉 Wayback toolbar。

当前项目重点是：

- 从 `dicomp.arri.de` 抓取页面、图片和 CSS
- 在原站不可用时自动回退到 Wayback Machine
- 把站内链接改写为本地相对路径
- 记录未成功抓到的页面或资源，以及它们被哪一页引用
- 用 Docker + nginx 提供本地访问

## 目录

- [arricompanion_mirror.py](./arricompanion_mirror.py)：主抓取脚本
- [tests](./tests)：单元测试
- [deploy/nginx-di-companion.conf](./deploy/nginx-di-companion.conf)：静态站点 nginx 配置
- [deploy/run-dicompanion-nginx.sh](./deploy/run-dicompanion-nginx.sh)：启动本地 nginx 容器的脚本
- [deploy/docker-nginx-notes.md](./deploy/docker-nginx-notes.md)：Docker 部署说明

## 抓取策略

脚本不是 headless 浏览器方案，而是 HTTP 解析方案。

主要行为：

- 抓 HTML 后，解析站内 `a/img/link/script`
- 仅跟进 `DIcompanion` 目录内的页面和资源
- CSS 内的 `url(...)` 也会继续跟进抓取
- 自动清理 Wayback toolbar、扩展注入和 archive 静态噪音
- 页面、CSS、图片分别使用不同的 Wayback 回退形式
  - HTML：普通 replay
  - CSS：`cs_`
  - 图片：`im_`
- 如果图片或 CSS 实际返回的是 Wayback HTML 包装页，会被判定为失败，不会误保存成伪资源

## 项目思路

这个项目的核心思路不是“把浏览器打开一遍然后把页面另存”，而是把整个问题拆成四层：

### 1. 先把“站内目标”定义清楚

脚本只处理：

- `dicomp.arri.de/digital/digital_systems/DIcompanion/` 下的 HTML
- 同目录体系里的 CSS、图片和字体类资源
- Wayback 对这些资源的归档版本

这一步的目的是把抓取范围收紧，避免把 archive 自己的静态文件、浏览器扩展注入内容或站外链接也一起带下来。

### 2. 用 HTTP 解析代替浏览器渲染

HTML 用 `HTMLParser` 解析：

- `<a href>`
- `<img src>`
- `<link href>`
- `<script src>`

CSS 再单独解析 `url(...)`。

这样做的好处是：

- 速度快
- 可控
- 不依赖 headless browser
- 更适合大批量静态镜像

### 3. 对“页面”和“资源”分别处理

页面和资源虽然都要下载，但处理逻辑不同：

- 页面下载后需要清理 Wayback toolbar，并把链接改写为本地相对路径
- CSS 下载后需要继续解析内部资源引用，并改写 `url(...)`
- 图片等二进制资源则直接落盘

因此脚本内部始终把“页面队列”和“资源队列”分开处理。

### 4. 把失败信息保留下来，便于人工补抓

不是所有页面或资源都能在原站或 Wayback 里稳定拿到，所以项目没有把“有失败就中断”当成默认策略，而是：

- 能抓到的先保存
- 抓不到的写进 `missing.txt`
- 额外记录它是被哪一页引用的

这样最终结果不会因为少数缺失项而整体不可用，你也能根据日志做人工补抓。

## 抓取流程

主脚本的大致流程是：

1. 从入口页面开始抓取
2. 页面抓取成功后，清理 Wayback 噪音
3. 解析页面中的站内链接，拆成“页面链接”和“资源链接”
4. 页面链接进入页面队列，资源链接进入资源队列
5. 页面写成清理后的本地 HTML，并把链接改写为相对路径
6. 资源下载后：
   - 如果是 CSS，继续解析 `url(...)`
   - 如果是图片等二进制，直接保存
7. 抓不到的内容写入 `missing_records`
8. 最后把 `missing_records` 输出成 `_logs/missing.txt`

## 代码结构

主脚本 [arricompanion_mirror.py](./arricompanion_mirror.py) 里，真正值得关注的不是“面向对象层次”，而是几个明确分工的类和函数。

### 类

- `_LinkCollector`
  - 一个很轻量的 `HTMLParser` 子类
  - 用来扫描 HTML 里的 `a/img/link/script`
  - 它不负责下载，只负责把“可能要抓的站内目标”抽出来

- `FetchResult`
  - 一个简单的数据容器
  - 表示一次请求的结果，包含：
    - 最终 URL
    - 响应 body
    - content type
  - 这样调用方不需要直接依赖 `urlopen` 的响应对象

- `MissingRecord`
  - 一个缺失项的数据容器
  - 表示某个没成功抓到的页面或资源
  - 包含：
    - `resource`：本地路径名
    - `url`：原始地址
    - `referenced_by`：被哪些页面引用

- `InvalidFetchedContentError`
  - 一个语义化异常
  - 用来标记“请求成功了，但内容类型不对”的情况
  - 典型场景是：请求图片，结果拿到的是 Wayback 的 HTML 包装页

### 核心函数

- `fetch_url()`
  - 最底层下载函数
  - 只做一件事：发请求并返回 `FetchResult`

- `fetch_with_fallback()`
  - 在 `fetch_url()` 上加一层回退策略
  - 会按候选 URL 顺序尝试：
    - 原站
    - Wayback 的多个时间点
    - 针对 CSS 和图片使用 `cs_` / `im_`

- `_candidate_fallbacks()`
  - 负责生成一组可尝试的候选地址
  - 是“原站失败后去哪找归档”的核心

- `_validate_fetched_content()`
  - 校验请求回来的内容是否合理
  - 防止把 HTML 误存成 `.jpg/.png/.css`

- `extract_book_links()`
  - 从 HTML 中抽出站内链接
  - 输出的是规范化后的项目内相对目标

- `classify_targets()`
  - 把抽出来的目标拆成两类：
    - 页面
    - 资源

- `extract_css_links()`
  - 从 CSS 的 `url(...)` 中继续抽资源

- `strip_archive_noise()`
  - 清理 Wayback toolbar、archive 静态脚本和扩展注入噪音

- `_rewrite_html_links()`
  - 把 HTML 中的站内链接改写成本地相对路径

- `_rewrite_css_urls()`
  - 把 CSS 中的 `url(...)` 改写成本地相对路径

- `_local_path_for_url()`
  - 把站点 URL 映射为本地落盘路径

- `_canonical_local_key()`
  - 把相对路径、原站 URL、Wayback URL 统一成同一个“本地 key”
  - 这对去重、缺失记录和成功后清理缺失项很重要

- `_upsert_missing_record()`
  - 维护缺失项索引
  - 如果同一个资源被多个页面引用，会把 `referenced_by` 聚合起来

- `mirror_site()`
  - 主流程入口
  - 负责页面队列、资源队列、并发抓取、写文件和缺失日志
  - 可以把它看成整个项目的调度器

- `main()`
  - CLI 入口
  - 负责解析 `seed_url`、`--out`、`--workers`

## 输出结构

默认输出目录是当前工作目录下的 `DIcompanion/`。

例如在 `/Users/sbr/Downloads` 下运行：

```bash
python3 /Users/sbr/Downloads/zhxARRICOMPANION2DI/arricompanion_mirror.py
```

输出会落到：

```text
/Users/sbr/Downloads/DIcompanion
```

目录结构按原站路径镜像，不按“页面”分文件夹。这样做的原因是：

- 同一资源可能被多个页面复用
- 本地相对链接更稳定
- 后续手工补资源时更容易从路径反推原始 URL

## 使用方法

### 1. 抓整本书

```bash
python3 /Users/sbr/Downloads/zhxARRICOMPANION2DI/arricompanion_mirror.py
```

等价于：

```bash
python3 /Users/sbr/Downloads/zhxARRICOMPANION2DI/arricompanion_mirror.py \
  http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html \
  --out /Users/sbr/Downloads/DIcompanion \
  --workers 4
```

### 2. 从某一页开始抓

注意：传入单页 URL 只是把它作为起点，脚本仍然会继续顺着站内链接往下抓，不是严格的“单页模式”。

```bash
python3 /Users/sbr/Downloads/zhxARRICOMPANION2DI/arricompanion_mirror.py \
  http://dicomp.arri.de/digital/digital_systems/DIcompanion/ch03.html \
  --out /Users/sbr/Downloads/zhxARRICOMPANION2DI/singlepage-output \
  --workers 4
```

### 3. 运行测试

```bash
python3 -m unittest discover -s /Users/sbr/Downloads/zhxARRICOMPANION2DI/tests -v
```

## missing.txt 怎么看

抓取结束后，如果有未成功拿到的页面或资源，会写到：

```text
DIcompanion/_logs/missing.txt
```

每一段格式如下：

```text
resource=alias.html
url=http://dicomp.arri.de/digital/digital_systems/DIcompanion/alias.html
referenced_by=ch03.html
```

字段含义：

- `resource`：缺失条目的本地路径名
- `url`：对应原始地址
- `referenced_by`：是被哪些已抓到的页面引用出来的

注意这里的“缺失条目”不只包括图片/CSS，也包括没成功抓到的 HTML 页面。

## 本地访问

项目当前提供了一套最小的 Docker + nginx 访问方式。

### 启动容器

```bash
bash /Users/sbr/Downloads/zhxARRICOMPANION2DI/deploy/run-dicompanion-nginx.sh
```

默认行为：

- 宿主机监听 `80`
- 容器名：`dicompanion-static`
- 站点目录挂载为 `/Users/sbr/Downloads/DIcompanion`
- 访问地址：`http://localhost/DIcompanion/`

如果容器名已存在，需要先删掉旧容器：

```bash
docker rm -f dicompanion-static
```

然后再重新启动。

## 已知限制

- “从单页开始抓”当前并不是硬限制，仍会继续顺着站内链接爬整书
- 当前 Docker 启动脚本默认直接占用宿主机 `80`
- 如果本机 `nginx:alpine` 是 `amd64` 镜像，而机器是 Apple Silicon，会出现平台不匹配警告，但通常不影响静态站点访问
- 缺失日志是纯文本结构，便于人工查看，但还不是 JSON/TSV 这种更程序化的格式

## 建议的后续改进

- 增加严格单页模式，例如 `--single-page`
- 将缺失日志同时输出为 `jsonl` 或 `tsv`
- 让 Docker 启动脚本自动处理“同名容器已存在”的情况
- 显式支持 `--platform linux/arm64/v8` 以避免 Apple Silicon 上的镜像告警
