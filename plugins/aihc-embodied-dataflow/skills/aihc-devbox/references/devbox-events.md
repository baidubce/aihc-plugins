# 查询开发机启动事件

仅在开发机启动或调度异常时补充事件证据。接口契约见百舸公开 API 的 [查询开发机事件](https://cloud.baidu.com/doc/AIHC/s/ombkpjefv)；正常启动时无需做这一步。该接口与 RayJob 验收的训练作业接口分开。

用 `inventory` / `inspect` 确认同账号、同地域的 `devInstanceId`（`dv-*`）。`DescribeDevInstanceEvents` 为 HTTPS `GET /?action=DescribeDevInstanceEvents`，必需的 Query 参数是 `devInstanceId`、`startTime`、`endTime`。时间按 `YYYY-MM-DDTHH:MM:SS.sssZ` 使用 UTC，范围覆盖本次启动；`pageNumber` 从 1 开始。可加 `eventType=Warning` 只看告警，需要核对正常事件时去掉该筛选。

```bash
python3 '<aihc-devbox 目录>/scripts/aihc_api.py' call DescribeDevInstanceEvents \
  --region '<实例地域>' --method GET --param 'devInstanceId=<dv-*>' \
  --param 'startTime=<UTC 起始时间>' --param 'endTime=<UTC 结束时间>' \
  --param 'pageNumber=1' --param 'pageSize=20'
```

核对 `http`、`error`、`requestId` 和 `events`，按需保持条件不变逐页查询并对照 `totalCount`。只摘录相关 `type`、`reason`、时间与脱敏后的 `message`。没有事件不等于实例健康，也不代表实例不存在；仍以 `inspect` 回读实例状态和实际连接结果为准。查询接口报错时保留错误，不猜测或复用其他实例的 ID。
