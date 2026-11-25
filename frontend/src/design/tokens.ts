/**
 * 设计系统的唯一真值（single source of truth）。
 *
 * 同一个值从这里同时注入两个消费者：
 *   1. CSS 自定义属性 —— installDesignTokens() 在启动时写入 :root，style.css 只引用 var(--*)。
 *   2. ant-design-vue 的 ConfigProvider token —— antdThemeToken() 用同一批字面值构造。
 *
 * 用户运行时覆盖（强调色、玻璃强度、阅读排版）由 theme.ts / settings.ts 在注入之后叠加，
 * 属于「偏好层」而非「设计决策层」，二者不会互相污染。
 */

// ---------------------------------------------------------------------------
// 字体规范：中英字形统一对齐，消除跨字族混排导致的高低与粗细割裂
// ---------------------------------------------------------------------------
export const fontStacks = {
  sans: "'PingFang SC', 'Microsoft YaHei UI', 'Hiragino Sans GB', 'Microsoft YaHei', 'Source Han Sans SC', 'Noto Sans CJK SC', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
  serif: "'Source Han Serif SC', 'Noto Serif CJK SC', '思源宋体', 'Songti SC', 'STSong', 'Iowan Old Style', 'Palatino Linotype', Georgia, 'FangSong', 'SimSun', serif",
  kaiti: "'LXGW WenKai Screen', 'LXGW WenKai', '霞鹜文楷', 'STKaiti', 'KaiTi', '楷体', 'Songti SC', serif",
  display: "'PingFang SC', 'Microsoft YaHei UI', 'Hiragino Sans GB', 'Microsoft YaHei', 'Source Han Sans SC', 'Noto Sans CJK SC', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
  mono: "ui-monospace, 'SFMono-Regular', 'Cascadia Code', 'JetBrains Mono', Menlo, Consolas, 'Liberation Mono', monospace",
} as const

export const readerFontStacks: Record<'sans' | 'serif' | 'kaiti' | 'mono' | 'custom', string> = {
  sans: fontStacks.sans,
  serif: fontStacks.serif,
  kaiti: fontStacks.kaiti,
  mono: fontStacks.mono,
  custom: fontStacks.sans,
}

// 模块化字阶：相邻 display 台阶 ≥1.25×，body 固定 1rem 底线。
// 用自定义名而非覆盖 Tailwind 的 --text-*，避免把已调好的紧凑布局撑破。
export const fontSizeScale = {
  label: '0.75rem',   // 12px — 元数据/角标下限
  micro: '0.8125rem', // 13px
  small: '0.9375rem', // 15px
  body: '1rem',       // 16px
  lead: '1.1875rem',  // 19px
  title: '1.5rem',    // 24px
  h2: '1.875rem',     // 30px
  h1: '2.375rem',     // 38px
  display: '3rem',    // 48px
  hero: '3.75rem',    // 60px（≤6rem 上限）
} as const

export const lineHeights = {
  tight: '1.2',    // display / 标题
  snug: '1.4',     // 副标题
  normal: '1.55',  // UI 文本
  reading: '1.75', // 中文正文
} as const

export const tracking = {
  display: '-0.025em',
  title: '-0.015em',
  normal: '0',
  wide: '0.04em',
} as const

// 单一圆角刻度：全站风格统一，大圆角与药丸造型呼应。
export const radius = {
  xs: '4px',
  sm: '6px',
  md: '8px',
  lg: '12px',
  xl: '16px',
  '2xl': '20px',
  '3xl': '28px',
  full: '9999px',
} as const

// 4 单位基准间距刻度（1 单位 = 4px）。
export const spacing = {
  1: '4px', 2: '8px', 3: '12px', 4: '16px',
  5: '20px', 6: '24px', 8: '32px', 10: '40px', 12: '48px',
} as const

// 语义动效：只有一个被设计过的动效瞬间 + 一致的指数 ease-out。
export const motion = {
  easeOut: 'cubic-bezier(0.16, 1, 0.3, 1)',
  easeInOut: 'cubic-bezier(0.4, 0, 0.2, 1)',
  fast: '120ms',    // 即时反馈
  normal: '200ms',  // 状态切换
  smooth: '320ms',  // 布局/宽度
  focal: '560ms',   // 唯一被设计过的入场
} as const

// ---------------------------------------------------------------------------
// 语义色体系：现代明亮、通透纯净、高对比度
// ---------------------------------------------------------------------------
export interface SemanticPalette {
  surface: string
  surfaceRaised: string
  surfaceSunken: string
  borderSubtle: string
  textPrimary: string
  textSecondary: string
  textMuted: string
}

export interface ThemeStylePreset {
  id: string
  name: string
  tagline: string
  defaultColor: string
  light: SemanticPalette
  dark: SemanticPalette
}

export const lightPalette: SemanticPalette = {
  surface: '#f8fafc',
  surfaceRaised: '#ffffff',
  surfaceSunken: '#f1f5f9',
  borderSubtle: '#e2e8f0',
  textPrimary: '#0f172a',
  textSecondary: '#334155',
  textMuted: '#64748b',
}

export const darkPalette: SemanticPalette = {
  surface: '#0b0f19',
  surfaceRaised: '#131b2e',
  surfaceSunken: '#0e1524',
  borderSubtle: '#1e293b',
  textPrimary: '#f8fafc',
  textSecondary: '#cbd5e1',
  textMuted: '#94a3b8',
}

export const THEME_STYLES: Record<string, ThemeStylePreset> = {
  modern: {
    id: 'modern',
    name: '灵动现代',
    tagline: '亚克力通透微光与极简靛蓝',
    defaultColor: '#6366f1',
    light: lightPalette,
    dark: darkPalette,
  },
  chinese: {
    id: 'chinese',
    name: '新中式·宣纸墨韵',
    tagline: '古法宣纸温润底色与朱砂丹墨',
    defaultColor: '#b93a26',
    light: {
      surface: '#faf6ee',
      surfaceRaised: '#fffdf9',
      surfaceSunken: '#f2ece0',
      borderSubtle: '#e5ded1',
      textPrimary: '#1e1c19',
      textSecondary: '#47433c',
      textMuted: '#787368',
    },
    dark: {
      surface: '#161619',
      surfaceRaised: '#1f2025',
      surfaceSunken: '#111113',
      borderSubtle: '#2a2b30',
      textPrimary: '#f5efe4',
      textSecondary: '#c7bfb3',
      textMuted: '#8b8478',
    },
  },
  inkgold: {
    id: 'inkgold',
    name: '墨金雅颂',
    tagline: '温润流金与玄墨雅致',
    defaultColor: '#d97706',
    light: {
      surface: '#fbfaf6',
      surfaceRaised: '#ffffff',
      surfaceSunken: '#f3efea',
      borderSubtle: '#e6e0d4',
      textPrimary: '#181715',
      textSecondary: '#403d38',
      textMuted: '#736e65',
    },
    dark: {
      surface: '#121214',
      surfaceRaised: '#1b1a1f',
      surfaceSunken: '#0d0d0f',
      borderSubtle: '#29282e',
      textPrimary: '#faf8f2',
      textSecondary: '#d1cdc3',
      textMuted: '#969186',
    },
  },
  bamboo: {
    id: 'bamboo',
    name: '苍翠竹韵',
    tagline: '青竹幽林与水墨静谧',
    defaultColor: '#059669',
    light: {
      surface: '#f5f9f6',
      surfaceRaised: '#ffffff',
      surfaceSunken: '#ecf3ee',
      borderSubtle: '#d5e4d9',
      textPrimary: '#0f261c',
      textSecondary: '#294d3c',
      textMuted: '#587969',
    },
    dark: {
      surface: '#0c1612',
      surfaceRaised: '#13221b',
      surfaceSunken: '#08100d',
      borderSubtle: '#1d352b',
      textPrimary: '#edf7f1',
      textSecondary: '#b8d6c7',
      textMuted: '#7da392',
    },
  },
  nord: {
    id: 'nord',
    name: '极地冰川',
    tagline: '克制冷灰与冰原极简蓝',
    defaultColor: '#0284c7',
    light: {
      surface: '#f4f8fb',
      surfaceRaised: '#ffffff',
      surfaceSunken: '#e9f1f6',
      borderSubtle: '#d3e2ed',
      textPrimary: '#0f1d2a',
      textSecondary: '#2b4458',
      textMuted: '#5d7c97',
    },
    dark: {
      surface: '#0c141e',
      surfaceRaised: '#13202e',
      surfaceSunken: '#080d14',
      borderSubtle: '#1d3147',
      textPrimary: '#f0f5fa',
      textSecondary: '#bdd3e6',
      textMuted: '#7798b6',
    },
  },
  parchment: {
    id: 'parchment',
    name: '复古书卷',
    tagline: '怀旧羊皮纸与经典咖啡暖意',
    defaultColor: '#854d0e',
    light: {
      surface: '#faf5e8',
      surfaceRaised: '#fefcf6',
      surfaceSunken: '#f1ebd8',
      borderSubtle: '#e2d7be',
      textPrimary: '#261b12',
      textSecondary: '#4d3b2b',
      textMuted: '#7c6954',
    },
    dark: {
      surface: '#181410',
      surfaceRaised: '#231d17',
      surfaceSunken: '#130f0c',
      borderSubtle: '#362b22',
      textPrimary: '#f6ede0',
      textSecondary: '#d8c6b2',
      textMuted: '#9a8773',
    },
  },
  twilight: {
    id: 'twilight',
    name: '暮色幻紫',
    tagline: '静谧夜空与淡雅薰衣草紫',
    defaultColor: '#8b5cf6',
    light: {
      surface: '#f8f6fc',
      surfaceRaised: '#ffffff',
      surfaceSunken: '#f0ecfa',
      borderSubtle: '#dfd7f5',
      textPrimary: '#1b122c',
      textSecondary: '#3e2a5c',
      textMuted: '#6d578d',
    },
    dark: {
      surface: '#120d1c',
      surfaceRaised: '#1a1329',
      surfaceSunken: '#0d0915',
      borderSubtle: '#291e40',
      textPrimary: '#f7f4fc',
      textSecondary: '#d4c7ed',
      textMuted: '#9382b5',
    },
  },
}

/** 生成完整的 CSS 变量表。dark 决定使用哪套语义色，styleId 决定使用哪套主题风格。 */
export function cssVariables(dark: boolean, styleId: string = 'modern'): Record<string, string> {
  const preset = THEME_STYLES[styleId] ?? THEME_STYLES.modern!
  const c = dark ? preset.dark : preset.light
  return {
    '--font-sans': fontStacks.sans,
    '--font-serif': fontStacks.serif,
    '--font-display': fontStacks.display,
    '--font-mono': fontStacks.mono,

    // 注意：不在这里写 --reading-font-family。该变量由 settings.ts 独占——
    // 用户的 sans/serif/mono 阅读字体选择不能被主题切换覆盖掉。

    '--bg-surface': c.surface,
    '--bg-surface-raised': c.surfaceRaised,
    '--bg-surface-sunken': c.surfaceSunken,
    '--border-subtle': c.borderSubtle,
    '--border-glass': c.borderSubtle,
    '--text-primary': c.textPrimary,
    '--text-secondary': c.textSecondary,
    '--text-muted': c.textMuted,

    // 现代漫反射阴影体系
    '--shadow-sm': dark
      ? '0 1px 3px 0 rgba(0, 0, 0, 0.3)'
      : '0 1px 3px 0 rgba(15, 23, 42, 0.04), 0 1px 2px -1px rgba(15, 23, 42, 0.02)',
    '--shadow-card': dark
      ? '0 4px 20px -2px rgba(0, 0, 0, 0.4), 0 2px 6px -1px rgba(0, 0, 0, 0.2)'
      : '0 4px 20px -2px rgba(15, 23, 42, 0.05), 0 2px 6px -1px rgba(15, 23, 42, 0.02)',
    '--shadow-hover': dark
      ? '0 20px 32px -8px rgba(0, 0, 0, 0.6)'
      : '0 20px 32px -8px rgba(99, 102, 241, 0.12), 0 8px 16px -4px rgba(15, 23, 42, 0.04)',
    '--shadow-glow': '0 4px 14px 0 rgba(99, 102, 241, 0.35)',

    // 毛玻璃面板与边框
    '--glass-panel-bg': dark ? 'rgba(19, 27, 46, 0.85)' : 'rgba(255, 255, 255, 0.85)',
    '--glass-border': c.borderSubtle,
    '--glass-shadow': dark
      ? '0 8px 32px 0 rgba(0, 0, 0, 0.37)'
      : '0 8px 32px 0 rgba(31, 38, 135, 0.07)',

    '--ease-spring': motion.easeOut,
    '--ease-snappy': motion.easeOut,
    '--ease-smooth': motion.easeInOut,
    '--ease-out': motion.easeOut,
    '--ease-in-out': motion.easeInOut,
    '--duration-fast': motion.fast,
    '--duration-normal': motion.normal,
    '--duration-smooth': motion.smooth,
    '--duration-focal': motion.focal,

    '--radius-card': radius['2xl'],
    '--radius-btn': radius.xl,
  }
}

/** 把设计 token 写入 :root。由 theme.ts 的 applyDomTheme() 在每次模式切换时调用。 */
export function installDesignTokens(root: HTMLElement, dark: boolean, styleId: string = 'modern'): void {
  const vars = cssVariables(dark, styleId)
  for (const name of Object.keys(vars)) {
    root.style.setProperty(name, vars[name]!)
  }
}

/**
 * ant-design-vue 的 ConfigProvider token。antd 用颜色算法推导派生色，
 * 因此这里必须传字面值而非 var()，否则算法拿不到色值。色值与 cssVariables 同源。
 */
export function antdThemeToken(primaryColor: string, dark: boolean, styleId: string = 'modern'): Record<string, string | number | boolean> {
  const preset = THEME_STYLES[styleId] ?? THEME_STYLES.modern!
  const c = dark ? preset.dark : preset.light
  return {
    colorPrimary: primaryColor,
    colorInfo: primaryColor,
    colorLink: primaryColor,
    colorText: c.textPrimary,
    colorTextHeading: c.textPrimary,
    colorTextSecondary: c.textSecondary,
    colorTextTertiary: c.textMuted,
    colorTextQuaternary: c.textMuted,
    colorBgContainer: c.surfaceRaised,
    colorBgElevated: c.surfaceRaised,
    colorBgLayout: c.surface,
    colorBorder: c.borderSubtle,
    colorBorderSecondary: c.borderSubtle,
    borderRadius: 12,
    fontFamily: fontStacks.sans,
    wireframe: false,
  }
}
