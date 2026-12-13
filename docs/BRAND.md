# QBot 品牌与界面规范

来源：brand kit（`code.zip` 里的 Figma Make 导出，`src/App.tsx` 是整套规范的样例页）。
这份文档只记「落地到本仓库怎么用」，不重复样例页里的排版演示。

## 一、品牌标志

`src/components/BrandMark.vue`，64×64 画布，结构固定：

| 元素 | 含义 |
|---|---|
| 圆角方块底板 `rx=18` | 头像式容器，蓝 `#146BFF`（管理端用 ink `#111827`） |
| 白色对话气泡 | 字母 Q 的轮廓，代表对话 |
| 荧光绿尾巴 + 天线 | 信号点，代表机器人实时在线 |
| 两只眼睛 + 一个微笑 | 两点一线，保持亲和感 |

用法：

```vue
<BrandMark :size="30" />                 <!-- 侧栏 -->
<BrandMark :size="40" tone="ink" />      <!-- 管理后台 -->
<BrandMark :size="132" tone="plain" />   <!-- 只有图形，无底板 -->
```

**不要**改内部比例或把气泡/眼睛换成别的颜色：缩小到 24px 时靠的就是这几个高对比色块。
标志四周至少留 1/2 标志宽度的空白（样例页里有同样要求）。

同一份图形还有静态副本 `frontend/public/favicon.svg`（浏览器标签、`<meta theme-color="#146BFF">`）。

## 二、色彩

| 名称 | 值 | 用途 |
|---|---|---|
| QQ Blue | `#146BFF` | 主色：主按钮、链接、选中态、焦点环 |
| Signal Lime | `#C9FF3D` | 只做强调：在线点、热门、菜单选中信号、深色区块里的高亮字 |
| Cloud | `#F4F7FB` | 页面底色 |
| Ink | `#111827` | 正文；深色区块（登录左栏、空态首屏）背景 |
| 边框 | `#E3E8F0` / `#EDF1F7` | 卡片描边、表格分隔 |
| 文字次要/三级 | `#5B6472` / `#8A93A3` | 说明、表头、元信息 |

荧光绿**不能**当主色铺大面积（除了 8–40px 的强调块和小标签），否则整页会失焦。

## 三、字体与层级

字体栈：`Noto Sans SC → PingFang SC → Hiragino Sans GB → Microsoft YaHei`。
**不引 Google Fonts**：国内访问会卡住首屏；系统里没有 Noto 就用苹方/雅黑，视觉差异很小。

| 层级 | 用法 |
|---|---|
| 页面标题 | 28px / 900 / `letter-spacing: -0.045em`（`PageHeader`） |
| 区块标题 | 20px / 800 / `-0.03em` |
| 正文 | 14px / 400，行高 1.5715 |
| 说明与元信息 | 13.5px / 12px，`--brand-text-secondary` 或三级灰 |
| 数字 | `font-variant-numeric: tabular-nums`，表格里同比对齐 |

大标题一律收紧字距、加重字重；小字保持常规字重、颜色降一级。层级靠**字重 + 字号 + 颜色**三件事，
不靠加粗描边或投影。

## 四、形状与组件

- 按钮：胶囊（`border-radius: 999px`）、700 字重、主按钮带 `0 10px 24px rgba(20,107,255,.22)` 投影
- 卡片：20px 圆角、1px `#EDF1F7` 描边、仅在可点击时抬升 2px
- 标签：胶囊；状态标签用浅底 + 同色文字（运行中 `#10B981`、待验证 `#F59E0B`）
- 表格：表头 Cloud 底、只有横向分隔、行高 14/16 padding
- 输入：12px 圆角、40px 高、聚焦时 `0 0 0 3px rgba(20,107,255,.24)`
- 深色区块：Ink 底 + 56px 网格 + 一团荧光绿模糊光斑（登录左栏、机器人空态首屏）

这些都在 `brand-theme.js`（Ant token）与 `brand.css`（全局样式）里，页面不用重复写。

## 五、改视觉的正确姿势

1. 调色/圆角/字号 → 改 `src/styles/brand-theme.js` 的 token
2. token 表达不了的（背景纹理、焦点环、伪元素） → 改 `src/styles/brand.css`
3. 局部特殊处理 → 页面 `<style scoped>` 里用 `var(--brand-*)`，不要写死色值

改完跑一遍：

```bash
cd frontend
npm run check:setup      # 防「先用后定义」白屏
npm run check:render     # 42 个页面各 render 一次
npm run build
```
