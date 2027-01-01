# Pigit 发版手册

## 原则（强制）

- **Agent / 助手禁止**执行任何 `git tag`、`git push`（含删 tag、force-push、推远程分支）。
- 发版相关远程操作**只由维护者在本机执行**；助手最多：改版本与 CHANGELOG、本地 commit（仅当用户明确要求 commit 时）、**输出**待执行命令。
- 不要为了发版自动 `merge` 进 `main`；合并与打 tag 由维护者按清单操作。

## 发布机制（现状）

1. CI 在 tag `v*.*.*` 上跑 `publish` job（见 `.github/workflows/ci.yaml`）。
2. Tag 必须落在 **`origin/main` 历史内**，否则 publish 失败。
3. Tag 去掉 `v` 后必须等于 `pigit.const.__version__`。
4. 发布到 PyPI 使用 OIDC（`pypa/gh-action-pypi-publish`），不依赖本地 `twine`（`make release` 是本地备用路径，日常以 CI tag 为准）。

## 推荐流程（维护者）

在 `dev` 上完成功能与版本准备，再自行合并 / 打 tag / 推送。

### 1. 准备（可在 `dev`，助手可协助改文件）

- 更新 `pigit/const.py` 的 `__version__`（如 `1.11.1`）。
- 更新 `CHANGELOG.md` 对应章节。
- 本地测试：`make test` / `make lint`（按需）。
- Commit（示例 message）：`chore: bump version to x.y.z and update changelog`。

### 2. 合并到 main（维护者执行）

按团队习惯任选其一，例如 PR：

```bash
# 通过 GitHub PR：dev → main，合并后再打 tag
```

或本地（示例，**由维护者执行**）：

```bash
git checkout main
git pull origin main
git merge --ff-only dev   # 或按需非 ff；避免把「为发版而造的 merge」再 sync 回 dev
git push origin main
```

注意：若在 main 上产生了 `Merge branch 'dev' for …` 这类 commit，**不要**再把 main fast-forward 回 `dev`，以免污染 `dev` 历史。

### 3. 打 tag 并推送（维护者执行）

```bash
git checkout main
git pull origin main
# 确认 HEAD 上 __version__ 正确
python -c "from pigit.const import __version__; print(__version__)"

git tag -a "vX.Y.Z" -m "vX.Y.Z"
git push origin "vX.Y.Z"
```

推送 tag 后到 Actions 查看 `publish`：https://github.com/zlj-zz/pigit/actions

推送 tag 会同时触发两个工作流：

| 工作流 | 产物 | 目标 |
|---|---|---|
| `publish`（ci.yaml） | Python 包（sdist/wheel） | PyPI（OIDC） |
| `Binary distribution`（binary.yml） | 二进制 onedir 包 | GitHub Release（softprops 上传） |

### 4. 发布二进制产物（自动，随 tag 触发）

`binary.yml` 在 `v*.*.*` tag 上构建 macOS + Linux 的 onedir 包并上传到对应 GitHub Release：

- 产物：`pigit-{version}-{os}-{arch}.zip`（macOS）/ `pigit-{version}-{os}-{arch}.tar.gz`（Linux），内含单个 `pigit` 可执行文件 + `_internal/` 依赖目录。`g`/`r` 快捷别名自行 alias：`alias g='pigit cmd'`、`alias r='pigit repo'`（等价于 pip 版的 `g`/`r` 命令）。
- **版本号来自 `github.ref_name`**（tag 去 `v`），与 `pigit.const.__version__` 一致由 release 清单保证。
- Windows 二进制**不做**（用户用 pip 或 WSL）。
- 产物挂 Release 资产，不并入 PyPI。

**本地构建**：`make binary` → 输出到 `./.pyinstaller-dist/pigit/pigit`（`g`/`r` 同目录）。用专用 dotdir 作 work/dist 路径，避免遗留的 root 属主 `build/`/`dist/` 阻塞（CI 走默认路径不受影响）。**用 Python 3.14 构建**（冻结解释器是固定运行时，3.14 才带 argparse 帮助着色；CI binary.yml 已固定 3.14，本地请确保 `python3` 是 3.14）。

**使用（维护者在 Release notes 里注明）**：

```bash
# 解压后直接把目录放进 PATH，或创建符号链接：
tar -xzf pigit-2.6.0-linux-x86_64.tar.gz
sudo ln -s "$PWD/pigit/pigit" /usr/local/bin/pigit
ln -s "$PWD/pigit/g" /usr/local/bin/g
ln -s "$PWD/pigit/r" /usr/local/bin/r
```

#### macOS Gatekeeper（未签名）

二进制未做 codesign/notarize（无 Apple 开发者证书）。从网上下载的 zip 首次运行会被 Gatekeeper 拦截，**二选一**：

```bash
# 方式一：右键 → 打开 → 再打开（一次性豁免）
# 方式二：移除 quarantine 属性（对单个可执行文件执行）
xattr -d com.apple.quarantine /path/to/pigit/pigit
xattr -d com.apple.quarantine /path/to/pigit/g
xattr -d com.apple.quarantine /path/to/pigit/r
```

> 若未来取得证书，再补 codesign + notarize 工作流步骤（独立条目）。

#### 二进制与 pip 版冲突

- 同一台机器可能同时装了 pip 版 `pigit` 与二进制版。**装哪个用哪个**：`which pigit` 看 PATH 里谁在前，二进制目录在前则用二进制，pip 在前则用 pip 版。
- 建议：只保留一种（`pip uninstall pigit` 或移出二进制的 PATH 条目），避免两个版本行为不一致。

### 5. 同步 `dev`（可选）

仅当需要让 `dev` 包含 main 上已合并内容时再同步；优先 PR 或 cherry-pick，避免无意义的 merge commit 挂在 `dev` 上。

## 回退（维护者）

误推 tag / 误合 main 时，由维护者自行执行，例如：

```bash
# 删远程 tag
git push origin :refs/tags/vX.Y.Z
# 或
git push origin --delete vX.Y.Z

# 删本地 tag
git tag -d vX.Y.Z

# 将分支指回目标 commit（需 force-push 时务必确认）
git checkout <branch>
git reset --hard <commit>
git push --force-with-lease origin <branch>
```

若 PyPI 已成功发布该版本，删 tag **不会**下架包；需在 PyPI yank，或发下一个版本号。

## 助手协作边界（摘要）

| 允许 | 禁止 |
|------|------|
| 改 `__version__` / CHANGELOG | `git tag` / `git tag -d` |
| 本地测试、解释 CI 条件 | 任何 `git push`（含 `:refs/tags/...`） |
| **打印** merge / tag / push 命令给维护者 | 自动 merge 进 `main` 并推送 |
| 用户明确要求时本地 `git commit` | 替维护者完成发版远程步骤 |
