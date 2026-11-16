# Spec Delta

## Purpose

让用户能够从其他 RSS 阅读器迁入订阅列表，或把订阅列表带走，避免被锁定在本产品内。

## ADDED Requirements

### Requirement: OPML 导入

系统 SHALL 支持解析标准 OPML 2.0 文件并批量创建订阅。导入 MUST 容忍常见格式瑕疵，且部分条目失败不得导致整体回滚。

#### Scenario: 层级分类被还原

- **WHEN** 用户导入的 OPML 中订阅位于多层嵌套的 outline 下
- **THEN** 系统按嵌套路径还原分类结构

#### Scenario: 单个条目无效不影响其余

- **WHEN** 导入文件中某条目的 URL 无法抓取
- **THEN** 该条目被记入失败清单，其余条目正常订阅

#### Scenario: 重复源被合并

- **WHEN** 导入文件中包含已订阅的源
- **THEN** 系统不产生重复订阅，并在结果中标记为已跳过

#### Scenario: 文件格式不规范仍可解析

- **WHEN** 导入文件存在未转义字符或缺失 XML 声明
- **THEN** 系统仍能解析出其中的订阅条目

### Requirement: OPML 导出

系统 SHALL 支持将当前用户的订阅列表导出为标准 OPML，包含分类层级与源标题。

#### Scenario: 导出后可被其他阅读器导入

- **WHEN** 用户导出订阅并用其他主流阅读器导入
- **THEN** 分类结构与源地址保持完整

#### Scenario: 导出范围限于本人订阅

- **WHEN** 用户执行导出
- **THEN** 文件中只包含该用户已订阅的源
