/**
 * QBot 品牌设计 token（来自 brand kit：品牌标志 + 色彩 + 字体 + 组件规范）。
 *
 * 设计要点（照抄 brand kit，不做发挥）：
 *   QQ Blue   #146BFF  —— 主色，承担按钮、链接、选中态
 *   Signal    #C9FF3D  —— 荧光绿，只做强调（在线、热门、选中页码）
 *   Cloud     #F4F7FB  —— 页面底色
 *   Ink       #111827  —— 正文与深色区块
 *   圆角：控件 12 / 卡片 20 / 按钮 999（胶囊）
 *   字体：Noto Sans SC 优先，标题用 800–900 字重 + 收紧字距
 *
 * 走 Ant Design 的 ConfigProvider theme，而不是逐页面写 CSS——
 * 这样 42 个页面不改一行也能吃到新视觉。
 */

export const brandColors = {
  blue: '#146BFF',
  blueHover: '#3D82FF',
  blueActive: '#0F57D6',
  blueSoft: '#E8F0FF',
  lime: '#C9FF3D',
  limeSoft: '#EEFFCC',
  cloud: '#F4F7FB',
  ink: '#111827',
  inkSoft: '#1F2937',
  text: '#111827',
  textSecondary: '#5B6472',
  textTertiary: '#8A93A3',
  textQuaternary: '#B4BAC6',
  border: '#E3E8F0',
  borderSoft: '#EDF1F7',
  surface: '#FFFFFF',
  surfaceMuted: '#F7FAFE',
  success: '#10B981',
  warning: '#F59E0B',
  danger: '#EF4444',
}

const fontStack =
  '"Noto Sans SC", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", ' +
  '"Helvetica Neue", Inter, Arial, sans-serif'

export const brandTheme = {
  token: {
    colorPrimary: brandColors.blue,
    colorPrimaryHover: brandColors.blueHover,
    colorPrimaryActive: brandColors.blueActive,
    colorInfo: brandColors.blue,
    colorSuccess: brandColors.success,
    colorWarning: brandColors.warning,
    colorError: brandColors.danger,
    colorLink: brandColors.blue,
    colorLinkHover: brandColors.blueHover,

    colorText: brandColors.text,
    colorTextSecondary: brandColors.textSecondary,
    colorTextTertiary: brandColors.textTertiary,
    colorTextQuaternary: brandColors.textQuaternary,

    colorBgBase: brandColors.surface,
    colorBgLayout: brandColors.cloud,
    colorBgContainer: brandColors.surface,
    colorBgElevated: brandColors.surface,
    colorFillQuaternary: brandColors.cloud,
    colorFillTertiary: '#F1F4FA',
    colorFillSecondary: '#E9EEF6',

    colorBorder: brandColors.border,
    colorBorderSecondary: brandColors.borderSoft,

    borderRadius: 12,
    borderRadiusLG: 20,
    borderRadiusSM: 8,
    borderRadiusXS: 6,

    fontFamily: fontStack,
    fontSize: 14,
    lineHeight: 1.5715,
    fontWeightStrong: 700,

    controlHeight: 40,
    controlHeightLG: 48,
    controlHeightSM: 30,

    boxShadow: '0 1px 2px rgba(17, 24, 39, 0.04), 0 10px 28px rgba(17, 24, 39, 0.06)',
    boxShadowSecondary: '0 18px 48px rgba(17, 24, 39, 0.12)',
    boxShadowTertiary: '0 2px 8px rgba(17, 24, 39, 0.04)',

    motionDurationMid: '0.22s',
    motionEaseInOut: 'cubic-bezier(0.32, 0.72, 0, 1)',

    wireframe: false,
  },

  components: {
    Button: {
      // 品牌规范里按钮就是胶囊形
      borderRadius: 999,
      controlHeight: 40,
      controlHeightLG: 48,
      controlHeightSM: 32,
      fontWeight: 700,
      paddingInline: 22,
      paddingInlineLG: 28,
      paddingInlineSM: 16,
      primaryShadow: '0 10px 24px rgba(20, 107, 255, 0.22)',
      defaultShadow: 'none',
      dangerShadow: 'none',
    },
    Card: {
      borderRadiusLG: 20,
      paddingLG: 24,
      headerBg: 'transparent',
      headerFontSize: 15,
      headerHeight: 54,
      boxShadowTertiary: '0 1px 2px rgba(17, 24, 39, 0.03), 0 10px 26px rgba(17, 24, 39, 0.05)',
    },
    Input: { borderRadius: 12, controlHeight: 40, paddingInline: 14 },
    InputNumber: { borderRadius: 12, controlHeight: 40 },
    Select: { borderRadius: 12, controlHeight: 40, optionSelectedBg: brandColors.blueSoft },
    DatePicker: { borderRadius: 12, controlHeight: 40 },
    Table: {
      borderRadiusLG: 16,
      headerBg: brandColors.cloud,
      headerColor: brandColors.textTertiary,
      headerSplitColor: 'transparent',
      rowHoverBg: '#F6F9FE',
      borderColor: brandColors.borderSoft,
      cellPaddingBlock: 14,
      cellPaddingInline: 16,
      footerBg: 'transparent',
    },
    Modal: { borderRadiusLG: 22, paddingContentHorizontalLG: 26, titleFontSize: 18 },
    Drawer: { paddingLG: 24 },
    Menu: {
      itemBorderRadius: 12,
      itemHeight: 42,
      itemMarginInline: 10,
      itemMarginBlock: 3,
      itemSelectedBg: brandColors.blueSoft,
      itemSelectedColor: brandColors.blue,
      itemHoverBg: '#F1F5FB',
      itemColor: '#4B5563',
      subMenuItemBg: 'transparent',
      itemBg: 'transparent',
      iconMarginInlineEnd: 12,
      collapsedIconSize: 17,
      groupTitleColor: brandColors.textTertiary,
    },
    Tabs: {
      horizontalItemPadding: '12px 0',
      horizontalItemGutter: 28,
      titleFontSize: 14,
      inkBarColor: brandColors.blue,
      itemSelectedColor: brandColors.text,
      itemHoverColor: brandColors.blue,
    },
    Tag: {
      borderRadiusSM: 999,
      defaultBg: '#F1F4FA',
      defaultColor: brandColors.textSecondary,
      fontSizeSM: 12,
    },
    Badge: { dotSize: 7 },
    Switch: { handleSize: 18, trackMinWidth: 44, trackHeight: 24, colorPrimary: brandColors.blue },
    Alert: { borderRadiusLG: 16, withDescriptionPadding: '12px 16px' },
    Descriptions: { labelBg: brandColors.surfaceMuted },
    Form: { labelColor: brandColors.textSecondary, labelFontSize: 13, verticalLabelPadding: '0 0 6px' },
    Timeline: { itemPaddingBottom: 18 },
    Divider: { colorSplit: brandColors.borderSoft },
    Dropdown: { borderRadiusLG: 16, paddingBlock: 6 },
    Popover: { borderRadiusLG: 16 },
    Tooltip: { borderRadius: 10, colorBgSpotlight: 'rgba(17, 24, 39, 0.94)' },
    Statistic: { titleFontSize: 13, contentFontSize: 28 },
    Progress: { defaultColor: brandColors.blue },
    Pagination: { itemActiveBg: brandColors.blueSoft, borderRadius: 10 },
    Collapse: { headerBg: 'transparent', headerPadding: '12px 0', contentPadding: '0 0 12px' },
    Segmented: { itemSelectedBg: '#FFFFFF', trackBg: '#F1F4FA', borderRadius: 12 },
    Radio: { buttonSolidCheckedBg: brandColors.blue },
    Checkbox: { borderRadiusSM: 6 },
    Steps: { colorPrimary: brandColors.blue },
    Result: { titleFontSize: 22 },
  },
}

/** 旧代码里 App.vue 用的是 appleTheme，保留别名避免漏改。 */
export const appleTheme = brandTheme
