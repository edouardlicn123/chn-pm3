# deSPIRIA《精神战记》RE:WRITE 汉化版

![RE:WRITE 汉化版标题](assets/rewrite-logo.png)

Dreamcast 游戏《deSPIRIA》的简体中文汉化补丁，当前公开版本为 **build43**。

本仓库不提供游戏本体。使用补丁前，请自行准备合法持有的原版 CDI 镜像。

## build43 内容

- 主线剧情、系统菜单、战斗文本、道具、能力、精神体与地点文本汉化。
- 中文字体与动态文本显示适配。
- 地点标题、固定贴图和标题画面汉化。
- RE:WRITE 汉化组标题标志与金属色菜单字体。
- 合并群测反馈：店主称谓、莫里名称、机器人台词及地下水路语序修正。

## 使用方法（Windows）

1. 下载本仓库 Release 中的补丁包并解压。
2. 将原版镜像放到补丁目录，命名为 `jszj.cdi`。
3. 双击 `apply_patch.bat`。
4. 成功后会生成 `deSPIRIA_REWRITE_CN_build43.cdi`。

也可从 PowerShell 手动指定路径：

```powershell
.\tools\apply_patch.ps1 -SourceCdi "D:\Games\deSPIRIA.cdi" -OutputCdi "D:\Games\deSPIRIA_CN_build43.cdi"
```

## 镜像校验

| 文件 | SHA-256 |
|---|---|
| 所需原版 CDI | `244A5B3058DE7E49B4C23497B6EF53A56E6719B7AB38F8CF87E94636F07AB816` |
| 生成的 build43 | `A22E7E4D5E04E6154A88322F69936425AF16CF50D8275DEF864FC7C343734DA1` |

若原版哈希不符，脚本会停止，不会修改原文件。

补丁及脚本自身的校验值见 `checksums.sha256`。

## 攻略

`docs/精神战记_deSPIRIA_中文完整攻略_群测版.txt` 包含完整流程、Boss、系统与收集提示。攻略最初按 build40 编写；build43 继承其文本并加入后续反馈修复，因此路线仍然适用。

## 当前状态

build43 已通过：

- 原版与目标镜像 SHA-256 固定校验；
- 补丁重建后逐字节哈希验证；
- CDI 内资源静态回读；
- Flycast 启动、标题画面、读档和进入实际场景测试。

仍欢迎反馈少量语句不自然、特定分支换行或画面排版问题。反馈时请附章节、地点、前后文和完整截图。

## 版权与使用说明

- 原游戏及相关素材的权利归原权利方所有。
- 本项目为非商业同人汉化，不含可独立运行的完整游戏镜像。
- `LICENSE` 仅适用于本仓库编写的补丁脚本和文档，不涵盖原游戏及第三方素材。
