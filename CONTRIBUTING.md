# 参与贡献 · Contributing to 扶摇 FuYao

感谢你愿意让扶摇更好用。无论是修一个错别字、补一款国产模型、适配一个国产发行版，还是完善文档，都欢迎。

- 官网：<https://jishangtech.com>
- 微信公众号：**技赏科技JsTech**

## 开发环境

- 只需要 **Python 3.8+**，零第三方依赖；前端是可选的 `node --check` 语法检查。
- 不要求联网：全部测试与 `python3 -m fuyao demo` 都离线可跑。

```bash
git clone <你的仓库地址> && cd fuyao-cn
python3 -m unittest discover -s tests -v     # 全量回归
python3 -m fuyao demo                        # 终端离线演示
python3 -m fuyao serve --demo --no-browser   # 控制台（离线演示模式）
python3 packaging/build_zip.py               # 打包并自检
```

## 提交规范

1. 从 `main` 开分支：`feat/xxx`、`fix/xxx`、`docs/xxx`；
2. 一个 PR 只做一件事，说明「为什么」而不只是「做了什么」；
3. 提交信息建议采用 `<类型>: <一句话>`，类型用 `feat` / `fix` / `docs` / `test` / `refactor` / `chore`。

## 硬性约定

- **保持零第三方依赖**：运行时只能用标准库；新增逻辑若绕不开外部库，请先开 Issue 讨论。
- **Python 3.8 兼容**：不要使用 3.9+ 才有的语法/标准库接口（如 `str.removeprefix`、`X | Y` 类型注解）。
- **安全第一**：修改 `safety.py` 的命令白名单/硬拒绝/确认逻辑，必须同时补「应拒绝」和「应放行」用例；不得放宽硬拒绝。
- **密钥不入库、不回显**：任何日志、错误信息、历史记录都要经过 `util.redact()`；不得把密钥写进 `config.json`。
- **前端不加载外部资源**：控制台必须保持离线可用，CSP 为 `default-src 'self'`，只允许普通超链接跳转。
- **文档与测试同步**：测试数量、功能说明、CHANGELOG 要与代码一起更新。
- **中文优先**：用户可见文案、错误信息、注释用中文；标识符与命令动词用英文。

## 新增一个国产模型供应商

在 `fuyao/providers.py` 的 `PROVIDERS` 里加一项（`id`、`name`、`base_url`、`model`、`key_env`、`vision`），
并在 `tests/test_core_extras.py::TestProviderEndpoints::test_domestic_presets_use_openai_compatible_base` 里补上断言。
接口必须是 OpenAI 兼容的 `chat/completions` 与 `models`，否则需要单独实现适配器。

## 报告问题

- 普通缺陷：用仓库的「缺陷报告」Issue 模板，附上 `python3 -m fuyao doctor` 输出（已脱敏）。
- 安全问题：请勿公开利用细节，按 [SECURITY.md](SECURITY.md) 私下报告。
