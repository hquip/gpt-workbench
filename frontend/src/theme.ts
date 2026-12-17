import { theme } from 'antd'

export type ThemeMode = 'dark' | 'light'

/**
 * 界面用色统一在这里定义：antd token 与 CSS 变量共用同一份，
 * 页面里的内联样式一律写 var(--x)，切主题时不用改组件。
 */
interface Palette {
  bgLayout: string
  bgContainer: string
  bgElevated: string
  bgSubtle: string
  border: string
  borderStrong: string
  text: string
  textSecondary: string
  textMuted: string
  accent: string
  accentHover: string
  accentSoft: string
  success: string
  successSoft: string
  warning: string
  warningSoft: string
  danger: string
  dangerSoft: string
  logBg: string
  logBorder: string
  logText: string
  logMuted: string
  logSuccess: string
  logWarning: string
  logDanger: string
  selectionBg: string
  spotlightBg: string
}

const darkPalette: Palette = {
  bgLayout: '#0c1422',
  bgContainer: '#141f31',
  bgElevated: '#1b2940',
  bgSubtle: '#19263b',
  border: '#253249',
  borderStrong: '#37465e',
  text: '#e8edf7',
  textSecondary: '#a6b5ca',
  textMuted: '#889ab3',
  accent: '#6d9bff',
  accentHover: '#94b5ff',
  accentSoft: 'rgba(109,155,255,0.13)',
  success: '#5bcba5',
  successSoft: 'rgba(91,203,165,0.12)',
  warning: '#ecc079',
  warningSoft: 'rgba(236,192,121,0.12)',
  danger: '#f490a1',
  dangerSoft: 'rgba(244,144,161,0.12)',
  logBg: '#0c1524',
  logBorder: '#293951',
  logText: '#d1def1',
  logMuted: '#92a5bf',
  logSuccess: '#72dbb3',
  logWarning: '#f2ca8b',
  logDanger: '#f799aa',
  selectionBg: 'rgba(109,155,255,0.3)',
  spotlightBg: '#25354e',
}

const lightPalette: Palette = {
  bgLayout: '#f3f5f9',
  bgContainer: '#ffffff',
  bgElevated: '#ffffff',
  bgSubtle: '#f7f9fc',
  border: '#e6ebf2',
  borderStrong: '#d5dde9',
  text: '#18243b',
  textSecondary: '#5e6e85',
  textMuted: '#748299',
  accent: '#3869e8',
  accentHover: '#2454d0',
  accentSoft: '#edf2ff',
  success: '#218966',
  successSoft: '#eaf7f0',
  warning: '#aa731e',
  warningSoft: '#fff6e6',
  danger: '#c34d67',
  dangerSoft: '#fff0f3',
  logBg: '#f8faff',
  logBorder: '#e2e8f2',
  logText: '#33445f',
  logMuted: '#748299',
  logSuccess: '#218966',
  logWarning: '#946019',
  logDanger: '#be3f5a',
  selectionBg: '#dce6ff',
  spotlightBg: '#18243b',
}

function buildTheme(palette: Palette, algorithm: typeof theme.darkAlgorithm) {
  return {
    token: {
      colorPrimary: palette.accent,
      colorInfo: palette.accent,
      colorSuccess: palette.success,
      colorWarning: palette.warning,
      colorError: palette.danger,
      colorBgBase: palette.bgContainer,
      colorTextBase: palette.text,
      colorBgContainer: palette.bgContainer,
      colorBgElevated: palette.bgElevated,
      colorBgLayout: palette.bgLayout,
      colorBorder: palette.borderStrong,
      colorBorderSecondary: palette.border,
      borderRadius: 10,
      controlHeight: 38,
      fontSize: 13,
      fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
      colorText: palette.text,
      colorTextSecondary: palette.textSecondary,
      colorTextTertiary: palette.textMuted,
      colorBgSpotlight: palette.spotlightBg,
      controlOutline: palette.accentSoft,
    },
    components: {
      Layout: {
        siderBg: palette.bgContainer,
        triggerBg: palette.bgElevated,
        triggerColor: palette.textSecondary,
      },
      Menu: {
        itemColor: palette.textSecondary,
        itemHoverBg: palette.bgSubtle,
        itemHoverColor: palette.text,
        itemSelectedBg: palette.accentSoft,
        itemSelectedColor: palette.text,
        subMenuItemBg: 'transparent',
      },
      Card: {
        headerBg: 'transparent',
        headerFontSize: 14,
        headerHeight: 58,
        paddingLG: 22,
        colorBorderSecondary: palette.border,
      },
      Table: {
        headerBg: palette.bgSubtle,
        headerColor: palette.textSecondary,
        headerSplitColor: 'transparent',
        rowHoverBg: palette.bgSubtle,
        borderColor: palette.border,
      },
      Modal: {
        contentBg: palette.bgElevated,
        headerBg: palette.bgElevated,
        titleColor: palette.text,
      },
      Tag: {
        defaultBg: palette.bgSubtle,
        defaultColor: palette.textSecondary,
      },
      Button: {
        primaryShadow: 'none',
        defaultShadow: 'none',
        dangerShadow: 'none',
      },
      Segmented: {
        itemSelectedBg: palette.accentSoft,
        itemSelectedColor: palette.text,
      },
    },
    algorithm,
  }
}

const darkTheme = buildTheme(darkPalette, theme.darkAlgorithm)
const lightTheme = buildTheme(lightPalette, theme.defaultAlgorithm)

const CSS_VAR_NAMES: Record<keyof Palette, string> = {
  bgLayout: '--bg-layout',
  bgContainer: '--bg-container',
  bgElevated: '--bg-elevated',
  bgSubtle: '--bg-subtle',
  border: '--border',
  borderStrong: '--border-strong',
  text: '--text',
  textSecondary: '--text-secondary',
  textMuted: '--text-muted',
  accent: '--accent',
  accentHover: '--accent-hover',
  accentSoft: '--accent-soft',
  success: '--success',
  successSoft: '--success-soft',
  warning: '--warning',
  warningSoft: '--warning-soft',
  danger: '--danger',
  dangerSoft: '--danger-soft',
  logBg: '--log-bg',
  logBorder: '--log-border',
  logText: '--log-text',
  logMuted: '--log-muted',
  logSuccess: '--log-success',
  logWarning: '--log-warning',
  logDanger: '--log-danger',
  selectionBg: '--selection-bg',
  spotlightBg: '--spotlight-bg',
}

/** 把当前主题写成 CSS 变量，登录页等没有 ConfigProvider 的地方也能取到同一套色。 */
export function applyThemeVars(mode: ThemeMode) {
  const palette = mode === 'light' ? lightPalette : darkPalette
  const root = document.documentElement
  for (const [key, name] of Object.entries(CSS_VAR_NAMES)) {
    root.style.setProperty(name, palette[key as keyof Palette])
  }
  root.style.setProperty('--sider-trigger-border', palette.border)
  root.classList.toggle('light', mode === 'light')
  root.style.colorScheme = mode
}

export { darkTheme, lightTheme, darkPalette, lightPalette }

export function getThemeMode(): ThemeMode { return localStorage.getItem('theme') === 'dark' ? 'dark' : 'light' }
