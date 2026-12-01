# 免费基金市场数据采集

Python 3.12；无付费行情密钥。北京时间周一至周五 **14:12、14:27** 请求采集。
GitHub cron 为 UTC `12,27 6 * * 1-5`，不承诺精确准点执行。工作日不等于交易日；假日仍运行并标注旧报价。

## 范围与数据源

| 数据 | 免费来源 | 说明 |
|---|---|---|
| 上证、深成、创业板、沪深300、中证500 | 腾讯财经 | 保留源站北京时间；不是全部A股 |
| 宽基、半导体、军工、医药、光伏、红利、黄金ETF | 腾讯财经 | 方向观察代理，不代表场外基金净值 |
| 016702全部可取得单位净值历史 | AKShare / 东方财富-天天基金 | 日期是净值所属日，非准确公布时刻；AKShare失败时解析同源JSON数组 |
| NQ、ES近月期货 | Yahoo Finance | 必须通过FUTURE类型校验；免费延迟数据，未知延迟不编造 |
| XAU/USD | 新浪伦敦金 | 场外现货参考/CFD，美元/金衡盎司；非COMEX期货 |

## 输出与核查

- `data/latest.md`：可读快照。
- `data/latest.json`：机器可读快照，含来源、源报价时间、采集时间、时效、原响应SHA256、运行ID和失败信息。
- `data/016702_nav.csv`：净值日期与单位净值。
- `data/snapshots/`：每次运行证据；GitHub Actions另保留30天运行产物。

部署检查时仓库已显示为公开。成功运行后可读取以下地址，读取时必须核验内容而非只看HTTP状态：

- https://raw.githubusercontent.com/ryanfu810/fanacy/main/data/latest.md
- https://raw.githubusercontent.com/ryanfu810/fanacy/main/data/latest.json
- https://raw.githubusercontent.com/ryanfu810/fanacy/main/data/016702_nav.csv

`REPORT_INSTRUCTIONS.txt`是增补文本，存入仓库并不意味着自动任务已被修改。若仓库以后改为私有，需要授权GitHub连接。

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python collect.py
```

工作流支持手动运行和程序变更后的自动测试。某数据失败时发布partial快照并让任务失败，防止把旧成功快照冒充本次成功。
`complete`只说明采集组件返回了合格结构，不代表价格实时、交易所验证或投资建议正确。报告必须在读取时重新核查时间。
源站接口可能变更、限流或拒绝访问，故提供逐项错误。没有将新浪NQ/ES CFD作为期货回退。

## 文档依据

- [AKShare基金接口](https://akshare.akfamily.xyz/data/fund/fund_public.html)
- [GitHub定时事件及延迟说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
- [新浪伦敦金参考报价](https://finance.sina.com.cn/futures/quotes/XAU.shtml)

取得当前披露持仓、汇率与基金申赎规则由日报另行核查；本采集器不自动生成持仓或收益预测。
