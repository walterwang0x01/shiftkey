样本文件说明（tests/fixtures/windows/）

这些样本按 PowerShell 5.1 `ConvertTo-Json -Compress` 的已知格式手写，没有在真机核对；
字段名 ProcessId、Name、CommandLine 来自 Win32_Process 的文档。

`cim_value_count.json` 是按 5.1 `ConvertTo-Json` 已知的老问题（把数组包成
`{"value":[...],"Count":n}`）加的形状，没在真机见过。
