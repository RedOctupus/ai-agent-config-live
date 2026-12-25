# Android 与 HarmonyOS 移动端测评 · v3.3.1

将整个 `evaluate-mobile-schemes` 目录交给能读取 [SKILL.md](SKILL.md) 的 Agent。保留同级的 `scripts/`、`kit/` 和清单。只复制入口文档无法运行。

本版按决定性事实提交判档，支持等效原件、局部更正、助手独立审核、已判贡献与未判区间。核硬门槛和易失现场后按改判价值选路。180 分钟为上限，全部已评且当版查漏通过、再测无价值可提前交。旧工作区仍用原版。

## 给 Agent 的一句话

> 从此目录读取 SKILL.md，运行 python3 -B start.py 检查环境。用 --init 在技能目录外新建独立工作区，按回执读取 manager、contract 和角色模板。先核本次设备和录制权限、模型路由及原始量表，缺项如实说明。

## 开始

在下载的技能目录里运行。默认只读，不安装全局技能，不联网、不启动设备、不派单。

```sh
python3 -B start.py
python3 -B start.py --init "$HOME/mobile-eval-work"
cd "$HOME/mobile-eval-work"
python3 -B scripts/mobile_skill_release.py sop
python3 -B scripts/review_desk.py
```

第二行仅首次需要。工作区必须是新目录。将本次产物、题面和原量表放进工作区的业务子目录，评测根目录 R 也须位于工作区内。把工作区作为 Agent 打开的项目。各角色按返回的绝对路径加载同一套工具，续单用 `python3 -B scripts/mobile_skill_release.py sop --root "$R"` 核对开工版本。保留原目录和原始材料，升级使用另一个新目录。运行记录和原件不要上传到配置仓。

## 主评打开记录

主评提交前用 Read 看原图或录像总览，免填已看。主会话在原交接事件按 [FLOW](kit/docs/memory/FLOW.md#主评打开记录与协作) 核本单 T3 记录。确认范围仅限图像送达和实际时点，完整观看与理解无法由此证明。缺少受支持的活动记录时保留待核，到期交当版。协作沿原任务分工，技术诊断只读，不逐题转发。

## 能用到哪一步

- Python 3.10+ 标准库即可校验和解包。正式受管执行环境为 macOS。主评与探索助手需要支持委托、完成事件和原会话续接的 T3，配 OpenCode Qwen4 Max xhigh。仅主评需要时使用 GPT-6.3 Astra xhigh 技术支持。普通 Agent 可读流程、检查输入并调用兼容的本地工具。缺少对应宿主或路由时不能声明双 Agent 已运行。
- Android 35 使用 JDK 17、SDK Platform 35、Build Tools 35.0.0、adb 与独立模拟器。路径可设 ANDROID_HOME 和 LAB_JAVA。系统只授权被测应用。若本次明确许可同机冷启重绑，计划与激活同加 `--allow-rebind`。授权与双指助手在目标机器用随包源码构建。
- 鸿蒙使用 DevEco Studio、HDC、配套镜像和系统转码工具。5.1.1 走单窗口，需有本机可用的构建和签名环境。6.1.1 必须另获专机完整画面授权，含输入法与系统弹窗，静音。按主机收帧时间记录，不据此判定精确用时。请按工作区里的 `scripts/mobile_lab/README.md` 说明操作。
- 仅使用鸿蒙 6.1.1 专机时需要追加投屏组件。可在原分发目录执行 `python3 -B start.py --prepare-hos download`，也可将 download 换成本地 [xdevice-devicetest 6.1.0.210](https://pypi.org/project/xdevice-devicetest/6.1.0.210/) 的 wheel 路径。校验 wheel 和指定 ARM64 组件摘要后只缓存该组件，不安装 Python 包，不触机。使用者须遵守原组件许可。
- 环境检查只确认本地路径和文件。模拟器是否空闲、镜像兼容性、签名、系统授权和模型能力均须按单确认。包中无账号、授权、私钥、设备数据、待测 APK/HAP 或历史测评材料。

## 分发范围与验证

包含项目 v3.3.1 发布清单的 194 个文件、运行脚本、角色模板和本地授权辅助程序源码。便携版将入口路径改为相对路径，授权由当前使用者决定。项目未发布的旧版 `references/`、历史回放样本和 Git 回退快照保留在原环境。依赖这些补充材料的旧版契约检查不能凭空通过。

工作区中可运行下列离线回归，不启动设备。未提供历史回放数据时，对应测试会跳过。

```sh
cd skills/evaluate-mobile-schemes/scripts
python3 -B -m unittest test_review_decision test_review_priorities test_review_managed test_review_live test_review_rebind test_review_status330 test_review_media_scope
```
