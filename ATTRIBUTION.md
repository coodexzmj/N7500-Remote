# 来源、署名与修改说明

## 原始基础版本

本项目以用户提供的源码包 **N7500 Remote 0.1.0 source-and-server** 为基础继续开发。

- 原始文件名：`N7500-Remote-0.1.0-source-and-server.zip`
- SHA-256：`1C1A9DDAB37CB7C9D0B9F35B0B4EE2BA64E1B2C1657D8C425549FD3A0532A992`
- 原始源码包由 **BI4AOO** 提供。
- 原始包中的既有代码和第三方组件，其权利仍归各自权利人所有。

本仓库按维护者确认的信息标注原始包由 BI4AOO 提供。如 BI4AOO 或其上游希望补充作者主页、公开仓库或版权行，可在保留现有来源记录的前提下继续补充。

## 后续修改作者与范围

**BI4BYF / coodexzmj** 仅作为后续修改者，在 BI4AOO 提供的原始包基础上完成了面向 N1 的后续工程，主要包括：

- 将服务端和网页控制台改为常驻 N1 的独立入口，移除依赖当前电脑的固定入口和固定局域网地址。
- 增加 N1 网页内的 Tailscale 状态、登录和 Serve 集成；仅使用私有 Tailnet Serve，不启用 Funnel。
- 增加安卓前台蓝牙网关的部署、连接说明和 N1 直连地址配置。
- 增加控制台密钥自定义、6～32 位长度校验、N1 持久化和登录会话处理。
- 增加网关密钥长度与空白字符校验，并移除源码中的真实凭据和专用地址。
- 增加真实发射开关、明确确认、PTT 单持有者、断线和超时释放逻辑。
- 增加 Apple HIG 风格网页、响应式布局、设备信道删除的确认/备份/回读保护和无障碍细节。
- 调整 SBC/PCM 解码、G.711 mu-law 浏览器播放、自适应抖动缓冲、积压追赶和接收诊断。
- 修复快速音频突发向多个监听者发布时可能压满有界队列的调度问题。
- 增加接收/发射录音、配额清理、测试和部署说明。

这些修改以 Apache License 2.0 发布。BI4BYF / coodexzmj 的署名仅覆盖上述后续修改，不代表原始包的作者身份。原始包中的第三方组件继续遵循其各自许可证，详见 `THIRD_PARTY_NOTICES.txt`。

## 研发演进背景

BI4BYF 此前在私有阶段使用过工作名 **N7500Link**。该工程仅用于说明本项目经历了从私有联调走向可公开发布版本的研发演进。

本次开源不包含、不复制、不链接其私有阶段的凭据、地址、日志、测试包或内部资料，也不改变该私有工程原有的可见性。

## 第三方来源

### benlink

- 作者：Kyle Husmann 及贡献者
- 仓库：https://github.com/khusmann/benlink
- 引入快照：`c4b9d22112402ea193d376f412bc028d1778fdb4`
- 许可证：Apache-2.0，许可证副本位于 `server/vendor/BENLINK-LICENSE`
- 使用范围：运行时使用协议模块。N7500 修改将 `benlink/__init__.py` 的控制器/音频主动导入改为惰性导入，以避免未使用的蓝牙和 pydantic 依赖；修改位置在该文件中标记。

### HTCommander

- 作者：Ylian Saint-Hilaire 及贡献者
- 仓库：https://github.com/Ylianst/HTCommander
- 参考快照：`0553ccde6752ad38b9b24f334bc675e98f42ab00`
- 使用方式：仅阅读其安卓蓝牙和音频实现，用于核对 UUID 与传输行为；未把该项目源码捆绑进本仓库。
- 许可证信息请以该上游项目为准。

### 运行时依赖

`aiohttp`、PyAV、`typing_extensions`、OkHttp/Okio/Kotlin、Android SDK、Gradle 和 Android Gradle Plugin 均由依赖管理器获取，不作为第三方源码快照提交。许可证清单见 `THIRD_PARTY_NOTICES.txt`。

## 再分发提示

再分发源码或二进制时，请保留：

- `LICENSE`
- `ATTRIBUTION.md`
- `THIRD_PARTY_NOTICES.txt`
- `server/vendor/BENLINK-LICENSE`
- 依赖安装后随附的许可证和通知文件（如适用）
