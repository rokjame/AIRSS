<script setup lang="ts">
/**
 * 现代全功能设置中心 (SettingsCenter)。
 * 统一整合：
 * 1. 阅读排版与行为偏好
 * 2. 视觉外观与主题风格 (深浅模式、强调色、毛玻璃强度、物理动效)
 * 3. AI 配置中心 (服务商、Base URL 快捷预设、API 密钥加密、连通性实时测试、分场景模型分配、翻译目标语言)
 * 4. 数据与 OPML 导入导出、未读计数纠偏
 * 5. 用户与权限管理 (管理员专属)
 * 6. 系统运行与关于
 */
import { computed, onMounted, ref, watch, type CSSProperties } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Slider as ASlider,
  Switch as ASwitch,
  Select as ASelect,
  Input as AInput,
  InputNumber as AInputNumber,
  InputPassword as AInputPassword,
  AutoComplete as AAutoComplete,
  Button as AButton,
  Upload as AUpload,
  Table as ATable,
  RadioGroup as ARadioGroup,
  RadioButton as ARadioButton,
  Modal as AModal,
  message,
} from 'ant-design-vue'
import {
  ReadOutlined,
  BgColorsOutlined,
  RobotOutlined,
  SyncOutlined,
  TeamOutlined,
  InfoCircleOutlined,
  DownloadOutlined,
  UploadOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  CheckOutlined,
  ThunderboltOutlined,
  SafetyCertificateOutlined,
  UserAddOutlined,
  ReloadOutlined,
  ApiOutlined,
  SettingOutlined,
  UndoOutlined,
  DeleteOutlined,
  ClockCircleOutlined,
  HistoryOutlined,
  PictureOutlined,
  DatabaseOutlined,
  ControlOutlined,
  DownOutlined,
} from '@ant-design/icons-vue'

import PageHeader from '@/components/PageHeader.vue'
import ModeIllustrations from '@/components/illustrations/ModeIllustrations.vue'
import { buildCustomFontStack, detectInstalledFonts, ensureWebFontLoaded } from '@/utils/font'
import {
  api,
  ApiError,
  type AiAdminConfig,
  type AiModelsRequest,
  type AiTestRequest,
  type AiTestResponse,
  type OpmlImportResult,
  type User,
  type AdminSettings,
  type CleanupConfig,
  type CleanupReport,
  type CleanupStats,
  type MediaConfig,
  type MediaStats,
  type SettingItem,
} from '@/api'
import { useFeedStore } from '@/stores/feed'
import { useAssistantStore } from '@/stores/assistant'
import { useSessionStore } from '@/stores/session'
import { readerFontStacks, THEME_STYLES } from '@/design/tokens'
import { resetMediaCacheFlag } from '@/utils/mediaProxy'
import {
  useSettingsStore,
  boldShadowCss,
  resolveFontSmoothing,
  shadowCss,
  strokeCss,
  READING_STROKE_MAX,
  READING_SHADOW_BLUR_MAX,
  READING_SHADOW_ALPHA_MAX,
  READING_INDENT_MAX,
  type ReaderFontFamily,
  type LetterSpacingOption,
  type TextAlignOption,
  type UiFontWeightOption,
  type FontSmoothingOption,
} from '@/stores/settings'
import { useThemeStore, type GlassIntensity, ACCENT_PRESETS } from '@/stores/theme'

const route = useRoute()
const router = useRouter()
const settings = useSettingsStore()
const themeStore = useThemeStore()
const feeds = useFeedStore()
const session = useSessionStore()

const isAdmin = computed(() => session.isAdmin)

const activeTab = ref('reading')

const navTabs = [
  { key: 'reading', label: '阅读排版', icon: ReadOutlined },
  { key: 'theme', label: '视觉与主题', icon: BgColorsOutlined },
  { key: 'ai-config', label: 'AI 配置中心', icon: RobotOutlined },
  { key: 'data', label: '数据与 OPML', icon: SyncOutlined },
  { key: 'advanced', label: '高级设置', icon: ControlOutlined, adminOnly: true },
  { key: 'users', label: '用户与权限', icon: TeamOutlined, adminOnly: true },
  { key: 'about', label: '系统与关于', icon: InfoCircleOutlined },
]

// 监听路由 query 切换对应 tab (如 /settings?tab=ai-config)
watch(
  () => route.query.tab,
  (tab) => {
    if (tab && typeof tab === 'string') {
      activeTab.value = tab
    }
  },
  { immediate: true },
)

function onTabChange(key: any) {
  const k = String(key)
  activeTab.value = k
  void router.replace({ query: { ...route.query, tab: k } })
}

// ==========================================
// 1. 阅读排版
// ==========================================
const fontOptions: { label: string; value: ReaderFontFamily }[] = [
  { label: '系统默认无衬线 (Sans-serif)', value: 'sans' },
  { label: '人文雅致宋体 (Serif)', value: 'serif' },
  { label: '中文楷体·文楷质感 (LXGW WenKai / 楷体)', value: 'kaiti' },
  { label: '技术等宽代码体 (Monospace)', value: 'mono' },
  { label: '自定义字体 (系统或网络字体)', value: 'custom' },
]

// 预置系统与常见高质量字体候选列表
const defaultSystemFonts = [
  '霞鹜文楷',
  'LXGW WenKai',
  '思源宋体',
  'Source Han Serif SC',
  '思源黑体',
  'Source Han Sans SC',
  '微软雅黑',
  'Microsoft YaHei',
  '苹方',
  'PingFang SC',
  '冬青黑体',
  'Hiragino Sans GB',
  '楷体',
  'KaiTi',
  '华文楷体',
  'STKaiti',
  '宋体',
  'SimSun',
  '华文宋体',
  'STSong',
  '得意黑',
  'Smiley Sans',
  'Georgia',
  'Iowan Old Style',
  'Palatino',
  'Fira Code',
  'JetBrains Mono',
]

const customFontSuggestions = ref<string[]>([...defaultSystemFonts])
const detectingFonts = ref(false)
const fontFileInput = ref<HTMLInputElement | null>(null)

async function detectLocalFonts() {
  if (typeof window !== 'undefined' && 'queryLocalFonts' in window) {
    detectingFonts.value = true
    try {
      const fonts = await (window as any).queryLocalFonts()
      const families = Array.from(new Set(fonts.map((f: any) => f.family))) as string[]
      if (families.length > 0) {
        customFontSuggestions.value = Array.from(new Set([...families, ...customFontSuggestions.value]))
        message.success(`成功探测并导入 ${families.length} 款本机系统字体！可在下拉框中直接选择`)
        return
      }
    } catch (err: any) {
      if (err?.name === 'NotAllowedError') {
        const detected = detectInstalledFonts()
        if (detected.length > 0) {
          customFontSuggestions.value = Array.from(new Set([...detected, ...customFontSuggestions.value]))
          message.info(`权限被拒，已通过 Canvas 探测出 ${detected.length} 款已安装中文字体`)
          return
        }
        message.warning('您拒绝了系统字体访问权限，已为您呈现内置主流字体列表')
        return
      }
    } finally {
      detectingFonts.value = false
    }
  }
  const detected = detectInstalledFonts()
  if (detected.length > 0) {
    customFontSuggestions.value = Array.from(new Set([...detected, ...customFontSuggestions.value]))
    message.success(`已通过字体渲染指纹探测出 ${detected.length} 款已装系统字体`)
  } else {
    message.info('当前浏览器不支持直接读取系统字体目录，已为您准备好 20+ 款内置跨平台字体库')
  }
}

async function handleImportFontFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return

  try {
    const arrayBuffer = await file.arrayBuffer()
    const fontName = file.name.replace(/\.[^/.]+$/, '').trim()
    const fontFace = new FontFace(fontName, arrayBuffer)
    const loadedFace = await fontFace.load()
    document.fonts.add(loadedFace)

    if (!customFontSuggestions.value.includes(fontName)) {
      customFontSuggestions.value.unshift(fontName)
    }
    settings.customFont = fontName
    settings.fontFamily = 'custom'
    message.success(`成功导入并装载字体【${fontName}】，已实时应用至阅读器！`)
  } catch (err) {
    message.error('字体文件解析失败，请确保导入合法的 .woff2 / .woff / .ttf / .otf 字体文件')
  } finally {
    input.value = ''
  }
}

const letterSpacingOptions: { label: string; value: LetterSpacingOption }[] = [
  { label: '紧凑 (-0.02em)', value: 'tight' },
  { label: '标准常规 (0)', value: 'normal' },
  { label: '舒适呼吸 (0.03em)', value: 'wide' },
  { label: '宽松疏朗 (0.06em)', value: 'wider' },
]

const textAlignOptions: { label: string; value: TextAlignOption }[] = [
  { label: '左对齐 (自然)', value: 'left' },
  { label: '两端对齐 (整齐)', value: 'justify' },
]

const uiWeightOptions: { label: string; value: UiFontWeightOption; desc: string }[] = [
  { label: '标准常规 (400)', value: 'normal', desc: '系统标准字重' },
  { label: '清晰适中 (500)', value: 'medium', desc: '字迹饱满清晰（推荐）' },
  { label: '加粗高对比 (600)', value: 'semibold', desc: '仅加粗字重，不再叠加描边' },
]

const fontSmoothingOptions: { label: string; value: FontSmoothingOption }[] = [
  { label: '系统智能 (自动)', value: 'auto' },
  { label: '次像素平滑 (Subpixel)', value: 'subpixel' },
  { label: '灰度平滑 (Antialiased)', value: 'antialiased' },
]

const renderPresets = [
  { id: 'clean', name: '标准原生', desc: '零增浓 · 零墨晕 · 原生锐利渲染' },
  { id: 'crisp', name: '锐利推荐', desc: '0.20 微墨夯实 · 无灰雾 · 零毛刺' },
  { id: 'paper', name: '纸墨质感', desc: '0.35 墨重 · 0.35px 自适应柔化' },
  { id: 'bold', name: '浓墨加重', desc: '0.55 墨重 · 0.45px 饱满读感' },
] as const

const chineseVariantOptions = [
  { label: '原网页文字 (跟随源文本，不强制转换)', value: 'original' },
  { label: '简体中文 (将文章标题、摘要与正文转为简体)', value: 'simplified' },
  { label: '繁體中文 (將文章標題、摘要與正文轉為繁體)', value: 'traditional' },
]

const languageOptions = [
  { label: '简体中文 (zh-CN)', value: '简体中文' },
  { label: '繁體中文 (zh-TW)', value: '繁體中文' },
  { label: 'English (en)', value: 'English' },
  { label: '日本語 (ja)', value: '日本語' },
  { label: 'Français (fr)', value: 'Français' },
  { label: 'Deutsch (de)', value: 'Deutsch' },
]

// 实时排版预览计算属性：确保与 ArticleReader 共用同一字体栈与无毛刺渲染输出
const previewFontFamily = computed(() => {
  if (settings.fontFamily === 'kaiti') {
    ensureWebFontLoaded('kaiti')
  }
  if (settings.fontFamily === 'custom' && settings.customFont.trim()) {
    ensureWebFontLoaded(settings.customFont)
    return buildCustomFontStack(settings.customFont)
  }
  return readerFontStacks[settings.fontFamily] || readerFontStacks.sans
})

const previewLetterSpacing = computed(() => {
  const map: Record<LetterSpacingOption, string> = {
    tight: '-0.02em',
    normal: '0',
    wide: '0.03em',
    wider: '0.06em',
  }
  return map[settings.letterSpacing] || '0'
})

const previewTextShadow = computed(() =>
  shadowCss(settings.readingShadowBlur, settings.readingShadowAlpha, {
    stroke: settings.readingStroke,
    dark: themeStore.isDark,
    fontWeight: settings.fontWeight,
  }),
)

const previewBoldShadow = computed(() =>
  boldShadowCss(settings.readingShadowBlur, settings.readingShadowAlpha, themeStore.isDark),
)

const previewThicken = computed(() => strokeCss(settings.readingStroke))

/** 首行缩进与对齐；与 `applyReaderStyles()` 写进 CSS 变量的口径保持一致。 */
const previewIndent = computed(() => {
  const v = Math.max(0, Math.min(READING_INDENT_MAX, Number(settings.readingIndent) || 0))
  return v > 0 ? `${v}em` : '0'
})

const previewAlign = computed(() => (settings.readingAlign === 'justify' ? 'justify' : 'left'))

const previewSmoothing = computed(() => resolveFontSmoothing(settings.readingSmoothing))

const previewTextStyle = computed<CSSProperties>(() => ({
  fontSize: `${settings.fontSize}px`,
  lineHeight: String(settings.lineHeight),
  fontWeight: String(settings.fontWeight),
  letterSpacing: previewLetterSpacing.value,
  fontFamily: previewFontFamily.value,
  WebkitTextStroke: previewThicken.value,
  textShadow: previewTextShadow.value,
  WebkitFontSmoothing: previewSmoothing.value.webkit,
  MozOsxFontSmoothing: previewSmoothing.value.moz,
  textRendering: 'optimizeLegibility',
  fontKerning: 'auto',
  fontOpticalSizing: 'auto',
  textIndent: previewIndent.value,
  textAlign: previewAlign.value,
}))

/**
 * 预览标题套用粗体豁免：只保留可选墨晕，豁免微墨增浓层，与阅读正文一致。
 */
const previewHeadingStyle = computed<CSSProperties>(() => ({
  fontSize: `${Math.round(settings.fontSize * 1.25)}px`,
  lineHeight: '1.35',
  fontWeight: String(Math.min(settings.fontWeight + 200, 800)),
  letterSpacing: previewLetterSpacing.value,
  fontFamily: previewFontFamily.value,
  WebkitTextStroke: '0px transparent',
  textShadow: previewBoldShadow.value,
  WebkitFontSmoothing: previewSmoothing.value.webkit,
  MozOsxFontSmoothing: previewSmoothing.value.moz,
  textRendering: 'optimizeLegibility',
  fontKerning: 'auto',
  fontOpticalSizing: 'auto',
}))

// ==========================================
// 2. 视觉外观与主题
// ==========================================
const glassOptions: { label: string; value: GlassIntensity; desc: string }[] = [
  { label: '关闭', value: 'none', desc: '纯色背景' },
  { label: '柔和', value: 'soft', desc: '8px 细腻磨砂' },
  { label: '平衡', value: 'balanced', desc: '16px 亚克力' },
  { label: '增强', value: 'deep', desc: '24px 高景深' },
]

const currentGlassIndex = computed({
  get: () => {
    const map: Record<GlassIntensity, number> = { none: 0, soft: 1, balanced: 2, deep: 3 }
    return map[themeStore.glassIntensity] ?? 2
  },
  set: (idx: number) => {
    const list: GlassIntensity[] = ['none', 'soft', 'balanced', 'deep']
    themeStore.setGlassIntensity(list[idx] || 'balanced')
  },
})

// ==========================================
// 3. AI 配置中心
// ==========================================
const aiLoading = ref(false)
const aiSaving = ref(false)
const aiTesting = ref(false)
const aiTestResult = ref<AiTestResponse | null>(null)

const aiForm = ref<AiAdminConfig>({
  provider: 'openai_compatible',
  base_url: 'https://api.openai.com/v1',
  api_key: '',
  api_key_set: false,
  models: {
    default: 'gpt-4o-mini',
    summary: '',
    translate: '',
    chat: '',
    embedding: '',
  },
  auto_translate_titles: false,
  target_language: '简体中文',
  monthly_budget_micros: 10_000_000,
  tagging_enabled: false,
  tagging_interval_minutes: 60,
  tagging_max_per_run: 20,
  tagging_daily_limit: 0,
  tagging_pending: 0,
  configured: false,
  supports_embeddings: false,
})

const providerOptions = [
  { value: 'openai_compatible', label: 'OpenAI Compatible (官方 / DeepSeek / Ollama / OneAPI)' },
  { value: 'anthropic', label: 'Anthropic Claude' },
]

const newApiKey = ref('')
const clearApiKeyFlag = ref(false)

// 上游模型清单只用于候选提示，拿不到时输入框仍可手填
const modelOptions = ref<string[]>([])
const modelsLoading = ref(false)
const modelSelectOptions = computed(() =>
  modelOptions.value.map((name) => ({ value: name, label: name })),
)

/** AutoComplete 默认按大小写敏感比较，模型名普遍带大写与斜杠，这里放宽。 */
function filterModelOption(input: string, option: { value?: unknown }): boolean {
  return String(option.value ?? '')
    .toLowerCase()
    .includes(input.trim().toLowerCase())
}

/**
 * 按当前设置算一天最多能抽多少篇，给「标签抽取频率与用量」做一句说明。
 *
 * 间隔为 0 表示每轮巡检都跑（30 秒一轮），理论上一天 2880 轮，
 * 但一轮几十秒且每轮的篇数有上限，所以这里取一个保守折算：
 * 只有填了间隔才按「1440 / 间隔 × 每轮篇数」估算，间隔为 0 就只报每轮篇数。
 */
const taggingDailyEstimate = computed(() => {
  const interval = Math.max(0, aiForm.value.tagging_interval_minutes || 0)
  const perRun = Math.max(0, aiForm.value.tagging_max_per_run || 20)
  const daily = Math.max(0, aiForm.value.tagging_daily_limit || 0)
  const byInterval = interval > 0 ? Math.floor(1440 / interval) * perRun : perRun
  const estimate = daily > 0 ? Math.min(byInterval, daily) : byInterval
  return estimate.toLocaleString('en-US')
})

interface AiPreset {
  name: string
  provider: string
  base_url: string
  defaultModel: string
  chatModel: string
  summaryModel: string
  embeddingModel: string
}

const aiPresets: AiPreset[] = [
  {
    name: 'DeepSeek 官方',
    provider: 'openai_compatible',
    base_url: 'https://api.deepseek.com/v1',
    defaultModel: 'deepseek-chat',
    chatModel: 'deepseek-chat',
    summaryModel: 'deepseek-chat',
    embeddingModel: '',
  },
  {
    name: 'OpenAI 官方',
    provider: 'openai_compatible',
    base_url: 'https://api.openai.com/v1',
    defaultModel: 'gpt-4o-mini',
    chatModel: 'gpt-4o',
    summaryModel: 'gpt-4o-mini',
    embeddingModel: 'text-embedding-3-small',
  },
  {
    name: 'Moonshot (Kimi)',
    provider: 'openai_compatible',
    base_url: 'https://api.moonshot.cn/v1',
    defaultModel: 'moonshot-v1-8k',
    chatModel: 'moonshot-v1-8k',
    summaryModel: 'moonshot-v1-8k',
    embeddingModel: '',
  },
  {
    name: 'Ollama 本地网关',
    provider: 'openai_compatible',
    base_url: 'http://localhost:11434/v1',
    defaultModel: 'qwen2.5:7b',
    chatModel: 'qwen2.5:7b',
    summaryModel: 'qwen2.5:7b',
    embeddingModel: 'bge-m3',
  },
  {
    name: 'SiliconFlow 硅基流动',
    provider: 'openai_compatible',
    base_url: 'https://api.siliconflow.cn/v1',
    defaultModel: 'Qwen/Qwen2.5-7B-Instruct',
    chatModel: 'Qwen/Qwen2.5-7B-Instruct',
    summaryModel: 'Qwen/Qwen2.5-7B-Instruct',
    embeddingModel: 'BAAI/bge-m3',
  },
]

function applyPreset(preset: AiPreset) {
  aiForm.value.provider = preset.provider
  aiForm.value.base_url = preset.base_url
  aiForm.value.models.default = preset.defaultModel
  aiForm.value.models.chat = preset.chatModel
  aiForm.value.models.summary = preset.summaryModel
  aiForm.value.models.embedding = preset.embeddingModel
  message.info(`已套用「${preset.name}」参数预设，请补充 API 密钥后保存`)
}

async function loadAiConfig() {
  if (!session.isAdmin) return
  aiLoading.value = true
  try {
    const config = await api.aiAdminConfig()
    aiForm.value = config
    newApiKey.value = ''
    clearApiKeyFlag.value = false
    void useAssistantStore().loadStatus()
    // 打开页面就把模型清单备好，用户点输入框即可下拉，不必先点按钮
    if (config.base_url.trim()) void loadModelOptions()
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : '加载 AI 配置失败'
    message.error(msg)
  } finally {
    aiLoading.value = false
  }
}

function buildAiProbePayload(): AiModelsRequest {
  const payload: AiModelsRequest = {
    provider: aiForm.value.provider,
    base_url: aiForm.value.base_url,
  }
  if (clearApiKeyFlag.value) {
    payload.clear_api_key = true
  } else {
    const key = newApiKey.value.trim() || aiForm.value.api_key
    if (key) payload.api_key = key
  }
  return payload
}

/** 静默拉模型清单，给下拉备料。失败只是没有候选，不弹错误。 */
async function loadModelOptions() {
  try {
    const res = await api.aiModels(buildAiProbePayload())
    if (res.ok) modelOptions.value = res.models || []
  } catch {
    // 候选清单拿不到不影响手填，这里刻意不提示
  }
}

async function handleSaveAiConfig() {
  aiSaving.value = true
  aiTestResult.value = null
  try {
    const payload: Parameters<typeof api.updateAiAdminConfig>[0] = {
      provider: aiForm.value.provider,
      base_url: aiForm.value.base_url,
      models: {
        default: aiForm.value.models.default,
        summary: aiForm.value.models.summary,
        translate: aiForm.value.models.translate,
        chat: aiForm.value.models.chat,
        embedding: aiForm.value.models.embedding,
      },
      auto_translate_titles: aiForm.value.auto_translate_titles,
      target_language: aiForm.value.target_language,
      monthly_budget_micros: aiForm.value.monthly_budget_micros,
      tagging_enabled: aiForm.value.tagging_enabled,
      tagging_interval_minutes: aiForm.value.tagging_interval_minutes,
      tagging_max_per_run: aiForm.value.tagging_max_per_run,
      tagging_daily_limit: aiForm.value.tagging_daily_limit,
    }
    if (clearApiKeyFlag.value) {
      payload.clear_api_key = true
    } else if (newApiKey.value.trim()) {
      payload.api_key = newApiKey.value.trim()
    }
    const updated = await api.updateAiAdminConfig(payload)
    aiForm.value = updated
    newApiKey.value = ''
    clearApiKeyFlag.value = false
    void useAssistantStore().loadStatus()
    message.success('AI 模型与网关配置已成功保存')
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : '保存 AI 配置失败'
    message.error(msg)
  } finally {
    aiSaving.value = false
  }
}

async function handleTestAiConnection() {
  aiTesting.value = true
  aiTestResult.value = null
  try {
    const payload: AiTestRequest = {
      ...buildAiProbePayload(),
      model: aiForm.value.models.default,
    }
    const res = await api.testAiAdminConfig(payload)
    aiTestResult.value = res
    if (res.ok) {
      message.success(`连接测试成功！响应模型：${res.model || aiForm.value.models.default}`)
    } else {
      message.warning(`连接未通过：${res.message || '请检查 Base URL 与 API 密钥'}`)
    }
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : '请求连接测试异常'
    aiTestResult.value = { ok: false, message: msg }
    message.error(msg)
  } finally {
    aiTesting.value = false
  }
}

/** 手动拉上游模型清单。允许用未保存的表单值，先看一眼再决定存什么。 */
async function handleFetchModels() {
  modelsLoading.value = true
  try {
    const res = await api.aiModels(buildAiProbePayload())
    if (!res.ok) {
      message.warning(res.message || '未能获取模型清单')
      return
    }
    modelOptions.value = res.models || []
    message.success(`已获取 ${modelOptions.value.length} 个可用模型`)
    // 当前填的模型不在清单里时要提醒：多半是名字拼错或被网关下线了
    const current = aiForm.value.models.default.trim()
    if (current && !modelOptions.value.includes(current)) {
      message.info(`当前默认模型「${current}」不在该服务的清单里，请确认名称`)
    }
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '获取模型清单失败')
  } finally {
    modelsLoading.value = false
  }
}

// ==========================================
// 4. 数据与 OPML
// ==========================================
const importing = ref(false)
const importResult = ref<OpmlImportResult | null>(null)
const recomputing = ref(false)

async function handleOpmlUpload(file: File) {
  importing.value = true
  importResult.value = null
  try {
    const res = await api.importOpml(file)
    importResult.value = res
    message.success(`OPML 导入完成：新增 ${res.imported} 个订阅`)
    await feeds.refreshAll()
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : 'OPML 导入失败，请检查文件格式'
    message.error(msg)
  } finally {
    importing.value = false
  }
  return false
}

function handleExportOpml() {
  const url = api.exportOpmlUrl()
  const a = document.createElement('a')
  a.href = url
  a.download = 'airss-subscriptions.opml'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  message.success('已触发 OPML 文件下载')
}

async function handleRecomputeCounts() {
  recomputing.value = true
  try {
    const res = await api.recomputeCounts()
    await feeds.refreshAll()
    message.success(res.fixed > 0 ? `已校正 ${res.fixed} 处未读计数偏差` : '计数状态完全一致，无偏差')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '重新计算计数失败')
  } finally {
    recomputing.value = false
  }
}

// ==========================================
// 4.5 存储清理（管理员）
// ==========================================
const cleanupLoading = ref(false)
const cleanupSaving = ref(false)
const cleanupRunning = ref(false)
const cleanupStats = ref<CleanupStats | null>(null)
const cleanupPreview = ref<CleanupReport | null>(null)
const cleanupForm = ref<CleanupConfig>({
  enabled: false,
  content_retention_days: 30,
  article_retention_days: 0,
})

// 保留期是"天数"，给几档常用值比让用户敲数字更省事；0 单独表示"不清理"。
const retentionOptions = [
  { label: '从不清理', value: 0 },
  { label: '7 天', value: 7 },
  { label: '14 天', value: 14 },
  { label: '30 天', value: 30 },
  { label: '60 天', value: 60 },
  { label: '90 天', value: 90 },
  { label: '180 天', value: 180 },
  { label: '365 天', value: 365 },
]
const contentRetentionOptions = retentionOptions.filter((o) => o.value > 0)

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[index]}`
}

async function loadCleanup() {
  if (!session.isAdmin) return
  cleanupLoading.value = true
  try {
    const stats = await api.storageCleanup()
    cleanupStats.value = stats
    cleanupForm.value = { ...stats.config }
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '加载清理配置失败')
  } finally {
    cleanupLoading.value = false
  }
}

async function handleSaveCleanup() {
  cleanupSaving.value = true
  cleanupPreview.value = null
  try {
    const saved = await api.setStorageCleanup(cleanupForm.value)
    cleanupForm.value = { ...saved }
    message.success(saved.enabled ? '已开启自动清理' : '已关闭自动清理')
    await loadCleanup()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '保存清理配置失败')
  } finally {
    cleanupSaving.value = false
  }
}

async function handlePreviewCleanup() {
  cleanupRunning.value = true
  try {
    const report = await api.previewCleanup()
    cleanupPreview.value = report
    message.info(
      report.cleanable_contents > 0
        ? `将清理 ${report.cleanable_contents} 条正文缓存，另有 ${report.protected_articles} 篇文章受保护`
        : '当前没有可清理的正文缓存',
    )
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '预估清理量失败')
  } finally {
    cleanupRunning.value = false
  }
}

async function handleRunCleanup() {
  cleanupRunning.value = true
  try {
    const report = await api.runCleanup()
    cleanupPreview.value = report
    const total = report.contents_deleted + report.articles_deleted
    if (total === 0) {
      message.info('没有符合清理条件的数据')
    } else {
      message.success(
        `已清理 ${report.contents_deleted} 条正文、${report.articles_deleted} 篇文章，释放 ${formatBytes(report.freed_bytes)}`,
      )
    }
    await loadCleanup()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '执行清理失败')
  } finally {
    cleanupRunning.value = false
  }
}

// ==========================================
// 4.6 图片缓存（管理员）
// 源站防盗链会让正文里的图全变破图，开启后由服务端代抓一次并落盘。
// ==========================================
const mediaLoading = ref(false)
const mediaSaving = ref(false)
const mediaPruning = ref(false)
const mediaStats = ref<MediaStats | null>(null)
const mediaForm = ref<MediaConfig>({
  enabled: false,
  max_size_mb: 200,
  max_age_days: 7,
})

const mediaSizeOptions = [
  { label: '64 MB', value: 64 },
  { label: '128 MB', value: 128 },
  { label: '200 MB', value: 200 },
  { label: '512 MB', value: 512 },
  { label: '1 GB', value: 1024 },
  { label: '2 GB', value: 2048 },
]
const mediaAgeOptions = [
  { label: '3 天', value: 3 },
  { label: '7 天', value: 7 },
  { label: '14 天', value: 14 },
  { label: '30 天', value: 30 },
  { label: '90 天', value: 90 },
]

async function loadMedia() {
  if (!session.isAdmin) return
  mediaLoading.value = true
  try {
    const stats = await api.mediaStats()
    mediaStats.value = stats
    mediaForm.value = {
      enabled: stats.enabled,
      max_size_mb: stats.max_size_mb,
      max_age_days: stats.max_age_days,
    }
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '加载图片缓存配置失败')
  } finally {
    mediaLoading.value = false
  }
}

async function handleSaveMedia() {
  mediaSaving.value = true
  try {
    const saved = await api.setMediaConfig(mediaForm.value)
    mediaForm.value = { ...saved }
    // 阅读器缓存的开关标志要跟着失效，否则刷新前仍按旧值决定改不改写
    resetMediaCacheFlag()
    message.success(saved.enabled ? '已开启图片缓存' : '已关闭图片缓存')
    await loadMedia()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '保存图片缓存配置失败')
  } finally {
    mediaSaving.value = false
  }
}

async function handlePruneMedia() {
  mediaPruning.value = true
  try {
    const result = await api.pruneMedia()
    message.success(
      result.freed_bytes > 0
        ? `已回收 ${formatBytes(result.freed_bytes)}`
        : '没有需要回收的图片',
    )
    await loadMedia()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '回收失败')
  } finally {
    mediaPruning.value = false
  }
}

// ==========================================
// 4.7 高级设置（管理员）
// 后端 settings_schema 登记的通用设置项，这里按 category 自动分组渲染。
// 跳过两类：dedicated_ui 的项在前面各自的专属区块里已有更合适的交互，
// read_only 的项（ai_config）不允许从这里写。
// ==========================================
const advancedLoading = ref(false)
const advancedSaving = ref(false)
const advancedItems = ref<SettingItem[]>([])
// 用宽松类型承载草稿值：控件按 kind 分支渲染，编译期无法收窄到具体类型
const advancedDraft = ref<Record<string, any>>({})

const CATEGORY_LABELS: Record<string, string> = {
  general: '通用',
  search: '检索与聚合',
  storage: '存储',
  integration: '外部集成',
  security: '抓取与安全',
}

const advancedGroups = computed(() => {
  const groups: { key: string; label: string; items: SettingItem[] }[] = []
  for (const item of advancedItems.value) {
    if (item.dedicated_ui || item.read_only) continue
    let group = groups.find((g) => g.key === item.category)
    if (!group) {
      group = {
        key: item.category,
        label: CATEGORY_LABELS[item.category] ?? item.category,
        items: [],
      }
      groups.push(group)
    }
    group.items.push(item)
  }
  return groups
})

const advancedDirty = computed(() =>
  advancedItems.value.some((item) => {
    if (item.dedicated_ui || item.read_only) return false
    return advancedDraft.value[item.key] !== item.value
  }),
)

async function loadAdvanced() {
  if (!session.isAdmin) return
  advancedLoading.value = true
  try {
    const snapshot = await api.settings()
    advancedItems.value = snapshot.settings
    const draft: Record<string, any> = {}
    for (const item of snapshot.settings) draft[item.key] = item.value
    advancedDraft.value = draft
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '加载高级设置失败')
  } finally {
    advancedLoading.value = false
  }
}

async function handleSaveAdvanced() {
  // 只提交改动过的项，没动的不写库，省得把别人的并发修改覆盖回去
  const patch: Record<string, unknown> = {}
  for (const item of advancedItems.value) {
    if (item.dedicated_ui || item.read_only) continue
    if (advancedDraft.value[item.key] !== item.value) {
      patch[item.key] = advancedDraft.value[item.key]
    }
  }
  if (Object.keys(patch).length === 0) {
    message.info('没有需要保存的改动')
    return
  }
  advancedSaving.value = true
  try {
    await api.updateSettings(patch)
    message.success(`已更新 ${Object.keys(patch).length} 项设置`)
    await loadAdvanced()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '保存高级设置失败')
  } finally {
    advancedSaving.value = false
  }
}

async function handleResetAdvanced() {
  await loadAdvanced()
}

/**
 * 数值项的取值范围。只在真的有上下限时才放进去——
 * 传 `undefined` 会在 exactOptionalPropertyTypes 下报类型错。
 */
function advancedRange(item: SettingItem): any {
  const range: Record<string, number> = {}
  if (item.minimum !== null) range.min = item.minimum
  if (item.maximum !== null) range.max = item.maximum
  return range
}

// ==========================================
// 5. 用户与权限管理 (管理员)
// ==========================================
const adminLoading = ref(false)
const users = ref<User[]>([])
const adminSettings = ref<AdminSettings | null>(null)
const openRegisterSwitch = ref(false)
const modalVisible = ref(false)
const submittingUser = ref(false)
const newUserForm = ref({ email: '', password: '', display_name: '' })

async function loadAdminUsers() {
  if (!session.isAdmin) return
  adminLoading.value = true
  try {
    const [uList, aSet] = await Promise.all([api.adminUsers(), api.adminSettings()])
    users.value = uList
    adminSettings.value = aSet
    openRegisterSwitch.value = aSet.registration_open
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : '加载用户管理数据失败'
    message.error(msg)
  } finally {
    adminLoading.value = false
  }
}

async function handleToggleRegistration(val: any) {
  const checked = Boolean(val)
  try {
    await api.setRegistration(checked)
    openRegisterSwitch.value = checked
    message.success(checked ? '已开启开放注册' : '已关闭开放注册')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '修改注册策略失败')
  }
}

async function handleCreateUser() {
  if (!newUserForm.value.email || !newUserForm.value.password) {
    message.warning('请填写完整的邮箱与密码')
    return
  }
  submittingUser.value = true
  try {
    await api.register(newUserForm.value.email, newUserForm.value.password, newUserForm.value.display_name)
    message.success('新用户创建成功')
    modalVisible.value = false
    newUserForm.value = { email: '', password: '', display_name: '' }
    await loadAdminUsers()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '创建用户失败')
  } finally {
    submittingUser.value = false
  }
}

const userColumns = [
  { title: '用户身份', dataIndex: 'email', key: 'email' },
  { title: '角色', dataIndex: 'role', key: 'role', width: 120 },
  { title: '用户 ID', dataIndex: 'id', key: 'id', width: 90 },
]

onMounted(() => {
  if (session.isAdmin) {
    void loadAiConfig()
    void loadAdminUsers()
    void loadCleanup()
    void loadMedia()
    void loadAdvanced()
  }
})
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <!-- 全站统一标准化标题栏 -->
    <PageHeader
      title="系统设置中心"
      subtitle="定制阅读排版、视觉质感、AI 模型网关与数据同步"
      :icon="SettingOutlined"
    />

    <!-- 设置主容器：水平双栏布局，左侧常显导航不随右侧滚动，右侧独立滚动且防横向抖动 -->
    <div class="min-h-0 flex-1 flex flex-col md:flex-row overflow-hidden bg-[var(--bg-surface)]">
      <!-- 左侧设置导航栏：标准统一规格 aside -->
      <aside class="w-full md:w-64 lg:w-72 shrink-0 border-b md:border-b-0 md:border-r border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]/70 backdrop-blur-md flex flex-col min-h-0 select-none">
        <!-- 统一标准侧栏头 (h-12, px-4, border-b) -->
        <div class="h-12 px-4 border-b border-[var(--border-subtle)] flex items-center justify-between shrink-0">
          <div class="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
            <SettingOutlined class="text-[var(--primary-color)] text-sm" />
            <span>设置中心导航</span>
          </div>
          <span class="text-[11px] text-[var(--text-muted)] font-medium">
            {{ navTabs.filter((t) => !t.adminOnly || isAdmin).length }} 个配置模块
          </span>
        </div>

        <!-- 统一导航条目容器 -->
        <div class="flex-1 overflow-y-auto p-2.5 space-y-1">
          <button
            v-for="item in navTabs"
            :key="item.key"
            v-show="!item.adminOnly || isAdmin"
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="[
              activeTab === item.key
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] border-transparent'
            ]"
            @click="onTabChange(item.key)"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <component :is="item.icon" class="text-sm shrink-0" />
              <span class="truncate">{{ item.label }}</span>
            </div>
            <span v-if="item.key === 'ai-config' && aiForm.configured" class="size-1.5 rounded-full bg-[var(--primary-color)]" />
          </button>
        </div>
      </aside>

      <!-- 右侧独立滚动内容面板：拥有独立滚动条与 scrollbar-gutter: stable，切换时绝无横向移位与闪烁 -->
      <main class="flex-1 min-w-0 h-full overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable] bg-[var(--bg-surface)]">
        <div class="mx-auto max-w-4xl space-y-6">
          <!-- 1. 阅读排版：彻底模块化重构，建立清晰边界感与专业无级渲染引擎 -->
          <div v-show="activeTab === 'reading'" class="space-y-6">
            <!-- 置顶吸顶固定：排版与渲染效果实时预览 (不透明实底、无合成层模糊，保证原生次像素精度) -->
            <section
              class="sticky top-0 z-30 rounded-2xl border-2 border-[var(--primary-color)]/35 bg-[var(--bg-surface-raised)] p-4 sm:p-5 shadow-md space-y-3"
            >
              <div class="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
                <div class="flex items-center gap-2">
                  <span class="size-2 rounded-full bg-[var(--primary-color)] animate-pulse"></span>
                  <h3 class="text-xs sm:text-sm font-bold text-[var(--text-primary)]">排版与渲染效果实时预览</h3>
                  <span class="text-[10px] px-2 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold">置顶固定 · 实时预览</span>
                </div>
                <!-- 实时渲染参数矩阵指示胶囊 -->
                <div class="flex flex-wrap items-center gap-1.5 text-[11px] font-mono">
                  <span class="px-2 py-0.5 rounded-md bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                    增浓 <strong class="text-[var(--primary-color)]">{{ Math.round(settings.readingStroke * 100) }}%</strong>
                  </span>
                  <span class="px-2 py-0.5 rounded-md bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                    墨晕 <strong class="text-[var(--primary-color)]">{{ settings.readingShadowBlur.toFixed(2) }}px @ {{ Math.round(settings.readingShadowAlpha * 100) }}%</strong>
                  </span>
                  <span class="px-2 py-0.5 rounded-md bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                    {{ settings.fontSize }}px / 字重 {{ settings.fontWeight }} / 行高 {{ settings.lineHeight }}x
                  </span>
                  <span class="px-2 py-0.5 rounded-md bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)]">
                    {{ settings.readingSmoothing }}
                  </span>
                </div>
              </div>

              <!-- 模拟真实阅读正文区域：去除透明/transition 以防止滑杆拖动时产生合成模糊 -->
              <div
                class="rounded-xl border border-[var(--border-subtle)] p-4 sm:p-5 bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs overflow-hidden max-h-56 overflow-y-auto"
              >
                <div :style="{ maxWidth: `${settings.measure}ch` }">
                  <div class="text-[11px] text-[var(--primary-color)] font-bold tracking-wide uppercase mb-1.5 flex items-center gap-1.5 select-none">
                    <span>正文排版与渲染效果实时预览</span>
                  </div>
                  <h4
                    class="mb-2 leading-snug text-[var(--text-primary)]"
                    :style="previewHeadingStyle"
                  >
                    优质阅读源于对文字排版与渲染细节的专注
                  </h4>
                  <p
                    class="text-[var(--text-secondary)]"
                    :style="{
                      ...previewTextStyle,
                      marginBottom: `${settings.paragraphSpacing * 0.75}em`,
                    }"
                  >
                    好的排版让内容自然呼吸。通过调整字号、粗细、行距与字间距，正文字迹清晰挺拔，适合在不同显示设备上长时间舒适阅读。
                  </p>
                  <p
                    class="text-[var(--text-secondary)]"
                    :style="previewTextStyle"
                  >
                    当前微墨增浓 {{ Math.round(settings.readingStroke * 100) }}%、墨晕 {{ settings.readingShadowBlur.toFixed(2) }}px，采用无毛刺次阈值渲染与自适应浅深背景校正，呈现沉稳温润的阅读质感。
                  </p>
                </div>
              </div>
            </section>

            <!-- 模块 1：排版布局与空间规格卡片 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-4">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-base shrink-0">
                    <ReadOutlined />
                  </div>
                  <div>
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">正文字形与排版规格</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">定制字号、粗细、行距、字间距、视宽与字体风格</p>
                  </div>
                </div>
                <a-button
                  type="link"
                  size="small"
                  class="text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] flex items-center gap-1 cursor-pointer"
                  @click="settings.resetDefaults"
                >
                  <UndoOutlined /> 恢复默认参数
                </a-button>
              </div>

              <!-- 双列响应式排版网格 -->
              <div class="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-5">
                <!-- 正文字号 -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <span class="text-[var(--text-secondary)] font-medium">正文字号大小 (Font Size)</span>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px]">{{ settings.fontSize }}px</span>
                  </div>
                  <a-slider v-model:value="settings.fontSize" :min="14" :max="26" :step="1" />
                </div>

                <!-- 正文行高倍率 -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <span class="text-[var(--text-secondary)] font-medium">正文行高倍率 (Line Height)</span>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px]">{{ settings.lineHeight }}x</span>
                  </div>
                  <a-slider v-model:value="settings.lineHeight" :min="1.4" :max="2.4" :step="0.05" />
                </div>

                <!-- 正文字体粗细 (字重) -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <span class="text-[var(--text-secondary)] font-medium">正文字体粗细 (Font Weight)</span>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px]">{{ settings.fontWeight }}</span>
                  </div>
                  <a-slider v-model:value="settings.fontWeight" :min="300" :max="700" :step="100" :marks="{ 300: '300', 400: '400', 500: '500', 600: '600', 700: '700' }" />
                </div>

                <!-- 正文字间距 (字距呼吸感) -->
                <div class="space-y-1.5">
                  <div class="text-xs text-[var(--text-secondary)] font-medium">正文字间距 (Letter Spacing)</div>
                  <div class="grid grid-cols-4 gap-1.5 p-1 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
                    <button
                      v-for="opt in letterSpacingOptions"
                      :key="opt.value"
                      type="button"
                      class="py-1 px-1.5 rounded-lg text-xs transition-colors cursor-pointer text-center font-medium"
                      :class="settings.letterSpacing === opt.value ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] font-bold shadow-2xs border border-[var(--border-subtle)]' : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'"
                      @click="settings.letterSpacing = opt.value"
                    >
                      {{ opt.label.split(' ')[0] }}
                    </button>
                  </div>
                </div>

                <!-- 段落垂直间距 -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <span class="text-[var(--text-secondary)] font-medium">段落垂直间距 (Paragraph Margin)</span>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px]">{{ settings.paragraphSpacing }}em</span>
                  </div>
                  <a-slider v-model:value="settings.paragraphSpacing" :min="1.0" :max="2.4" :step="0.05" />
                </div>

                <!-- 段落首行缩进 -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <span class="text-[var(--text-secondary)] font-medium">段落首行缩进 (First-line Indent)</span>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px]">
                      {{ settings.readingIndent > 0 ? `${settings.readingIndent}em` : '关闭' }}
                    </span>
                  </div>
                  <a-slider
                    v-model:value="settings.readingIndent"
                    :min="0"
                    :max="READING_INDENT_MAX"
                    :step="0.5"
                    :marks="{ 0: '关闭', 2: '2 字', 4: '4 字' }"
                  />
                  <p class="text-[11px] text-[var(--text-muted)] leading-relaxed">
                    中文出版物习惯首行空两字；图注、引用与列表内的段落不缩进。
                  </p>
                </div>

                <!-- 正文对齐方式 -->
                <div class="space-y-1.5">
                  <div class="text-xs text-[var(--text-secondary)] font-medium">正文对齐方式 (Text Align)</div>
                  <div class="grid grid-cols-2 gap-1.5 p-1 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
                    <button
                      v-for="opt in textAlignOptions"
                      :key="opt.value"
                      type="button"
                      class="py-1.5 px-2 rounded-lg text-xs transition-colors cursor-pointer text-center font-medium"
                      :class="settings.readingAlign === opt.value ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] font-bold shadow-2xs border border-[var(--border-subtle)]' : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'"
                      @click="settings.readingAlign = opt.value"
                    >
                      {{ opt.label }}
                    </button>
                  </div>
                </div>

                <!-- 最大阅读视宽 -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <span class="text-[var(--text-secondary)] font-medium">最大阅读栏宽 (Measure Limit)</span>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px]">{{ settings.measure }}ch</span>
                  </div>
                  <a-slider v-model:value="settings.measure" :min="50" :max="90" :step="1" />
                </div>
              </div>

              <!-- 正文字体系列与自定义输入 -->
              <div class="pt-4 border-t border-[var(--border-subtle)] space-y-3">
                <div>
                  <div class="text-xs text-[var(--text-secondary)] font-medium mb-1.5">阅读正文字体系列 (Font Family)</div>
                  <a-select v-model:value="settings.fontFamily" :options="fontOptions" class="w-full" />
                </div>

                <!-- 自定义字体管理器：支持下拉推荐、探测系统字体、上传本地字体 -->
                <div v-if="settings.fontFamily === 'custom'" class="p-4 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] space-y-3">
                  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div>
                      <div class="text-xs text-[var(--text-primary)] font-bold">自定义字体管理器</div>
                      <div class="text-[11px] text-[var(--text-muted)]">支持下拉选择精选字体、探测本机已安装字体，或导入本地字体文件</div>
                    </div>
                    <div class="flex items-center gap-2">
                      <!-- 探测系统字体按钮 -->
                      <button
                        type="button"
                        class="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/40 spring-transition cursor-pointer flex items-center gap-1 shadow-2xs"
                        :disabled="detectingFonts"
                        @click="detectLocalFonts"
                      >
                        <SyncOutlined :spin="detectingFonts" />
                        <span>{{ detectingFonts ? '探测中…' : '探测本机字体' }}</span>
                      </button>

                      <!-- 导入字体文件隐藏 Input -->
                      <input
                        ref="fontFileInput"
                        type="file"
                        accept=".woff2,.woff,.ttf,.otf"
                        class="hidden"
                        @change="handleImportFontFile"
                      />
                      <button
                        type="button"
                        class="px-2.5 py-1 text-xs rounded-lg border border-[var(--primary-color)]/30 bg-[var(--primary-color)]/10 text-[var(--primary-color)] hover:bg-[var(--primary-color)]/20 font-semibold spring-transition cursor-pointer flex items-center gap-1 shadow-2xs"
                        @click="fontFileInput?.click()"
                      >
                        <UploadOutlined />
                        <span>导入字体文件</span>
                      </button>
                    </div>
                  </div>

                  <!-- 下拉选择与手输组合 -->
                  <div class="space-y-1.5">
                    <div class="text-[11px] text-[var(--text-secondary)] font-medium">选择或输入字体族名称：</div>
                    <a-select
                      v-model:value="settings.customFont"
                      show-search
                      allow-clear
                      placeholder="从系统字体列表选择，或直接输入字体名称"
                      class="w-full"
                      :options="customFontSuggestions.map((font) => ({ label: font, value: font }))"
                    />
                    <div v-if="settings.customFont" class="flex items-center gap-2 text-[11px] text-[var(--primary-color)]">
                      <CheckCircleOutlined />
                      <span>已启用自定义字体：<strong>{{ settings.customFont }}</strong>（正文与预览已即刻生效）</span>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 模块 2：正文字体渲染与清晰度增强卡片 -->
            <section class="rounded-2xl border-2 border-[var(--primary-color)]/30 bg-[var(--bg-surface-raised)] p-6 shadow-sm space-y-5 relative overflow-hidden">
              <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)] text-white flex items-center justify-center text-base shrink-0 shadow-xs shadow-[var(--primary-color)]/25">
                    <ThunderboltOutlined />
                  </div>
                  <div>
                    <div class="flex items-center gap-2">
                      <h3 class="text-sm font-bold text-[var(--text-primary)]">字体渲染与清晰度增强</h3>
                      <span class="text-[10px] px-2 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold border border-[var(--primary-color)]/20">次阈值微墨增强</span>
                    </div>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">
                      采用无毛刺次阈值微墨与平台感知抗锯齿算法，优化 Windows / macOS 高分屏字体偏细、锯齿及暗色泛灰问题
                    </p>
                  </div>
                </div>
              </div>

              <!-- 专家预设一键切换芯片 -->
              <div class="space-y-2">
                <div class="text-xs text-[var(--text-secondary)] font-semibold flex items-center gap-1.5">
                  <span>快速应用预设方案：</span>
                  <span class="text-[11px] text-[var(--text-muted)] font-normal">点击一键应用，亦可在下方任意自由微调</span>
                </div>
                <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  <button
                    v-for="preset in renderPresets"
                    :key="preset.id"
                    type="button"
                    class="flex flex-col items-start p-2.5 rounded-xl border text-left transition-all duration-150 cursor-pointer"
                    :class="
                      (preset.id === 'clean' && settings.readingStroke === 0 && settings.readingShadowBlur === 0) ||
                      (preset.id === 'crisp' && settings.readingStroke === 0.2 && settings.readingShadowBlur === 0) ||
                      (preset.id === 'paper' && settings.readingStroke === 0.35 && settings.readingShadowBlur === 0.35) ||
                      (preset.id === 'bold' && settings.readingStroke === 0.55 && settings.readingShadowBlur === 0.45)
                        ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/8 ring-1 ring-[var(--primary-color)] shadow-2xs font-bold'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:border-slate-300 dark:hover:border-slate-700'
                    "
                    @click="settings.applyPreset(preset.id)"
                  >
                    <span class="text-xs font-bold text-[var(--text-primary)]">{{ preset.name }}</span>
                    <span class="text-[10px] text-[var(--text-muted)] mt-0.5 line-clamp-1 leading-tight">{{ preset.desc }}</span>
                  </button>
                </div>
              </div>

              <!-- 核心渲染微调滑块组 -->
              <div class="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-5 pt-3 border-t border-[var(--border-subtle)]">
                <!-- 1. 笔画增浓强度 (Ink Weight) -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <div>
                      <span class="text-[var(--text-secondary)] font-semibold">笔画增浓强度 (Ink Weight)</span>
                      <p class="text-[10px] text-[var(--text-muted)]">次阈值原地夯实笔画核心，无描边毛刺，粗体自动豁免</p>
                    </div>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px] shrink-0">
                      {{ Math.round(settings.readingStroke * 100) }}%
                    </span>
                  </div>
                  <a-slider
                    v-model:value="settings.readingStroke"
                    :min="0"
                    :max="READING_STROKE_MAX"
                    :step="0.01"
                    :marks="{ 0: '关闭', 0.2: '推荐', 0.5: '50%', 1.0: '100%' }"
                  />
                </div>

                <!-- 2. 墨晕柔和半径 (Ink Bloom) -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <div>
                      <span class="text-[var(--text-secondary)] font-semibold">边缘墨晕半径 (Ink Bloom)</span>
                      <p class="text-[10px] text-[var(--text-muted)]">自适应前景色柔化边缘（深色无灰雾），拉到 0 关闭</p>
                    </div>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px] shrink-0">
                      {{ settings.readingShadowBlur.toFixed(2) }}px
                    </span>
                  </div>
                  <a-slider
                    v-model:value="settings.readingShadowBlur"
                    :min="0"
                    :max="READING_SHADOW_BLUR_MAX"
                    :step="0.01"
                    :marks="{ 0: '关闭', 0.45: '微柔', 1.5: '1.5px', 4: '4px' }"
                  />
                </div>

                <!-- 3. 墨晕浓度 (Bloom Opacity) -->
                <div class="space-y-1">
                  <div class="flex justify-between items-center text-xs">
                    <div>
                      <span class="text-[var(--text-secondary)] font-semibold">墨晕浓度 (Bloom Opacity)</span>
                      <p class="text-[10px] text-[var(--text-muted)]">仅作用于开启的墨晕半径，随主题浅深自动校正</p>
                    </div>
                    <span class="font-mono text-[var(--primary-color)] font-bold px-2 py-0.5 rounded-md bg-[var(--primary-color)]/10 text-[11px] shrink-0">
                      {{ Math.round(settings.readingShadowAlpha * 100) }}%
                    </span>
                  </div>
                  <a-slider
                    v-model:value="settings.readingShadowAlpha"
                    :min="0"
                    :max="READING_SHADOW_ALPHA_MAX"
                    :step="0.01"
                    :marks="{ 0: '0%', 0.5: '50%', 1.0: '100%' }"
                  />
                </div>

                <!-- 4. 抗锯齿渲染平滑模式 -->
                <div class="space-y-1.5">
                  <div class="text-xs text-[var(--text-secondary)] font-semibold">抗锯齿平滑模式 (Font Smoothing)</div>
                  <div class="grid grid-cols-3 gap-1.5 p-1 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
                    <button
                      v-for="opt in fontSmoothingOptions"
                      :key="opt.value"
                      type="button"
                      class="py-1 px-1.5 rounded-lg text-xs transition-colors cursor-pointer text-center font-medium truncate"
                      :class="settings.readingSmoothing === opt.value ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] font-bold shadow-2xs border border-[var(--border-subtle)]' : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'"
                      @click="settings.readingSmoothing = opt.value"
                    >
                      {{ opt.label.split(' ')[0] }}
                    </button>
                  </div>
                  <div class="text-[11px] text-[var(--text-muted)]">系统智能模式会在 macOS 启用灰度抗锯齿，Windows 保留原生 ClearType</div>
                </div>
              </div>

              <!-- 全局界面字重与清晰度（同步联动全局 UI） -->
              <div class="pt-4 border-t border-[var(--border-subtle)] space-y-2">
                <div class="flex items-center justify-between">
                  <div class="text-xs text-[var(--text-secondary)] font-semibold">全局界面字重与厚重清晰度</div>
                  <span class="text-[11px] text-[var(--text-muted)]">贯穿全局按钮、导航栏、卡片文字</span>
                </div>
                <div class="grid grid-cols-3 gap-2.5">
                  <button
                    v-for="item in uiWeightOptions"
                    :key="item.value"
                    type="button"
                    class="p-2.5 rounded-xl border text-left transition-all duration-150 cursor-pointer"
                    :class="
                      settings.uiFontWeight === item.value
                        ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/8 ring-1 ring-[var(--primary-color)] shadow-2xs font-bold'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:border-slate-300 dark:hover:border-slate-700'
                    "
                    @click="settings.uiFontWeight = item.value"
                  >
                    <div class="text-xs font-bold text-[var(--text-primary)]">{{ item.label }}</div>
                    <div class="text-[10px] text-[var(--text-muted)] mt-0.5">{{ item.desc }}</div>
                  </button>
                </div>
              </div>
            </section>

            <!-- 模块 3：阅读自动化与语言偏好卡片 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="border-b border-[var(--border-subtle)] pb-3">
                <h3 class="text-sm font-bold text-[var(--text-primary)]">阅读自动化与本地化偏好</h3>
                <p class="text-xs text-[var(--text-muted)] mt-0.5">控制阅读流转自动化、全文免跳转抓取与繁简呈现偏好</p>
              </div>

              <div class="space-y-4">
                <!-- 自动标记已读 -->
                <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                  <div>
                    <div class="text-xs font-bold text-[var(--text-primary)]">进入阅读自动标记为已读</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">点击文章条目展示详情时自动将该文章设为已读</div>
                  </div>
                  <a-switch v-model:checked="settings.autoMarkRead" />
                </div>

                <!-- 自动提取原网页全文 -->
                <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                  <div>
                    <div class="text-xs font-bold text-[var(--text-primary)]">智能抓取全文（免跳转阅读）</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">当 RSS 仅提供简短摘要截断时，自动抓取原网页图文正文</div>
                  </div>
                  <a-switch v-model:checked="settings.autoFetchFullText" data-testid="switch-auto-fetch-full" />
                </div>

                <!-- 已读渐隐 -->
                <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                  <div>
                    <div class="text-xs font-bold text-[var(--text-primary)]">已读条目淡出</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">列表里把读过的文章调暗，未读的保持醒目；鼠标移上去会恢复全亮</div>
                  </div>
                  <a-switch v-model:checked="settings.fadeRead" data-testid="switch-fade-read" />
                </div>

                <!-- 正文显示方式 -->
                <div class="p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] space-y-2">
                  <div class="text-xs font-bold text-[var(--text-primary)]">正文显示方式</div>
                  <a-radio-group
                    v-model:value="settings.readerViewMode"
                    button-style="solid"
                    class="w-full"
                    data-testid="radio-view-mode"
                  >
                    <a-radio-button value="rendered" class="flex-1 text-center">纯正文排版</a-radio-button>
                    <a-radio-button value="webpage" class="flex-1 text-center">原网页快照</a-radio-button>
                  </a-radio-group>
                  <div class="text-[11px] text-[var(--text-muted)]">
                    纯正文把抽取结果按本站排版渲染，可调字号行距；原网页快照保留原站版式与配图，但不执行页面脚本，纯前端渲染的站点会显示不全。阅读中亦可随时通过顶栏切换。
                  </div>
                </div>

                <!-- 简繁中文偏好 -->
                <div class="p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] space-y-2">
                  <div class="text-xs font-bold text-[var(--text-primary)]">全局简繁中文呈现偏好</div>
                  <a-select
                    v-model:value="settings.chineseVariant"
                    :options="chineseVariantOptions"
                    class="w-full"
                    data-testid="select-chinese-variant"
                  />
                  <div class="text-[11px] text-[var(--text-muted)]">控制文章标题、摘要与正文的默认呈现模式，阅读中亦可随时通过顶栏一键切换</div>
                </div>
              </div>
            </section>
          </div>

          <!-- 2. 视觉外观与主题：模块化卡片群组，严整边界感 -->
          <div v-show="activeTab === 'theme'" class="space-y-6">
            <!-- 预设主题套系风格 (包含新中式风格等) -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-base shrink-0">
                    <BgColorsOutlined />
                  </div>
                  <div>
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">预设主题风格套系</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">一键切换整体色彩底色、温润宣纸感与视觉氛围</p>
                  </div>
                </div>
              </div>

              <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                <button
                  v-for="style in Object.values(THEME_STYLES)"
                  :key="style.id"
                  type="button"
                  class="flex items-start gap-3 p-3.5 rounded-xl border text-left transition-all duration-200 cursor-pointer"
                  :class="
                    themeStore.styleId === style.id
                      ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/8 shadow-sm font-bold ring-1 ring-[var(--primary-color)]'
                      : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:border-slate-300 dark:hover:border-slate-700'
                  "
                  @click="themeStore.setStyleId(style.id)"
                >
                  <div
                    class="size-6 rounded-full shrink-0 flex items-center justify-center mt-0.5 shadow-2xs"
                    :style="{ backgroundColor: style.defaultColor }"
                  >
                    <CheckOutlined v-if="themeStore.styleId === style.id" class="text-white text-[10px]" />
                  </div>
                  <div class="min-w-0 flex-1">
                    <div class="text-xs font-semibold text-[var(--text-primary)]">{{ style.name }}</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5 leading-tight">{{ style.tagline }}</div>
                  </div>
                </button>
              </div>
            </section>

            <!-- 显示外观与毛玻璃质感 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5">
              <div class="border-b border-[var(--border-subtle)] pb-3">
                <h3 class="text-sm font-bold text-[var(--text-primary)]">显示外观与环境质感</h3>
                <p class="text-xs text-[var(--text-muted)] mt-0.5">自适应浅色、深色模式与亚克力毛玻璃浓度</p>
              </div>

              <!-- 深浅模式切换：手绘纯矢量插图替代 emoji -->
              <div class="grid grid-cols-3 gap-3">
                <button
                  type="button"
                  class="group flex flex-col items-center justify-center gap-2 p-3.5 rounded-xl border text-xs font-semibold spring-transition cursor-pointer"
                  :class="
                    themeStore.mode === 'light'
                      ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs font-bold'
                      : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:border-[var(--text-muted)]'
                  "
                  @click="themeStore.setMode('light')"
                >
                  <ModeIllustrations mode="light" :active="themeStore.mode === 'light'" />
                  <span>浅色模式</span>
                </button>

                <button
                  type="button"
                  class="group flex flex-col items-center justify-center gap-2 p-3.5 rounded-xl border text-xs font-semibold spring-transition cursor-pointer"
                  :class="
                    themeStore.mode === 'dark'
                      ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs font-bold'
                      : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:border-[var(--text-muted)]'
                  "
                  @click="themeStore.setMode('dark')"
                >
                  <ModeIllustrations mode="dark" :active="themeStore.mode === 'dark'" />
                  <span>深色模式</span>
                </button>

                <button
                  type="button"
                  class="group flex flex-col items-center justify-center gap-2 p-3.5 rounded-xl border text-xs font-semibold spring-transition cursor-pointer"
                  :class="
                    themeStore.mode === 'system'
                      ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs font-bold'
                      : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:border-[var(--text-muted)]'
                  "
                  @click="themeStore.setMode('system')"
                >
                  <ModeIllustrations mode="system" :active="themeStore.mode === 'system'" />
                  <span>跟随系统</span>
                </button>
              </div>

              <!-- 毛玻璃亚克力浓度 -->
              <div class="pt-3 border-t border-[var(--border-subtle)] space-y-2">
                <div class="flex items-center justify-between text-xs">
                  <span class="font-semibold text-[var(--text-secondary)]">亚克力毛玻璃微光模糊 (Acrylic Blur)</span>
                  <span class="font-mono text-[var(--primary-color)] font-bold text-xs">{{ glassOptions[currentGlassIndex]?.label }} · {{ glassOptions[currentGlassIndex]?.desc }}</span>
                </div>
                <a-slider
                  v-model:value="currentGlassIndex"
                  :min="0"
                  :max="3"
                  :step="1"
                  :marks="{ 0: '关闭', 1: '柔和', 2: '平衡(推荐)', 3: '增强' }"
                />
              </div>
            </section>

            <!-- 品牌强调色与交互体验 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5">
              <div class="border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-base shrink-0">
                    <ThunderboltOutlined />
                  </div>
                  <div>
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">品牌色彩与交互动效</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">自选全局核心品牌强调色，并配置界面过渡动效与密度</p>
                  </div>
                </div>
              </div>

              <div class="grid grid-cols-2 sm:grid-cols-5 gap-3">
                <button
                  v-for="color in ACCENT_PRESETS"
                  :key="color.id"
                  type="button"
                  class="group relative flex flex-col items-center gap-2 p-3 rounded-xl border spring-transition duration-200 cursor-pointer"
                  :class="
                    themeStore.primaryColor.toLowerCase() === color.color.toLowerCase()
                      ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/5 shadow-sm'
                      : 'border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:border-slate-300 dark:hover:border-slate-700'
                  "
                  @click="themeStore.setPrimaryColor(color.color)"
                >
                  <div
                    class="w-7 h-7 rounded-full flex items-center justify-center spring-transition"
                    :style="{ backgroundColor: color.color }"
                  >
                    <CheckOutlined v-if="themeStore.primaryColor.toLowerCase() === color.color.toLowerCase()" class="text-white text-xs" />
                  </div>
                  <span class="text-xs font-medium text-[var(--text-primary)]">{{ color.name }}</span>
                </button>
              </div>

              <!-- 动效与密度开关网格 -->
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-4 border-t border-[var(--border-subtle)]">
                <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                  <div>
                    <div class="text-xs font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
                      <ThunderboltOutlined class="text-[var(--primary-color)]" />
                      <span>平滑界面过渡动效</span>
                    </div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">开启后享受平滑弹性缓动过渡效果</div>
                  </div>
                  <a-switch
                    :checked="themeStore.motionEnabled"
                    @change="(val: any) => themeStore.setMotionEnabled(Boolean(val))"
                  />
                </div>

                <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                  <div>
                    <div class="text-xs font-semibold text-[var(--text-primary)]">紧凑信息密度模式</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">适度压缩列表间距以容纳更多条目</div>
                  </div>
                  <a-switch
                    :checked="themeStore.compact"
                    @change="(val: any) => themeStore.setCompact(Boolean(val))"
                  />
                </div>
              </div>
            </section>
          </div>

          <!-- 3. AI 配置中心 (核心模块) -->
          <div v-show="activeTab === 'ai-config'" class="space-y-6">
            <!-- 非管理员提示 -->
            <div v-if="!session.isAdmin" class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-8 text-center shadow-xs">
              <SafetyCertificateOutlined class="text-3xl text-amber-500 mb-2" />
              <h4 class="text-sm font-bold text-[var(--text-primary)]">需要系统管理员权限</h4>
              <p class="text-xs text-[var(--text-muted)] mt-1.5 max-w-md mx-auto">
                AI 服务网关、模型分配与密钥配置属于系统全局级核心参数，请使用系统管理员账号登录后进行配置。
              </p>
            </div>

            <!-- 管理员配置面板 -->
            <template v-else>
              <!-- 快捷模型预设 -->
              <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
                <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                  <div class="flex items-center gap-2.5">
                    <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                      <ApiOutlined />
                    </div>
                    <div>
                      <h3 class="text-sm font-bold text-[var(--text-primary)]">常用服务商一键配置预设</h3>
                      <p class="text-xs text-[var(--text-muted)] mt-0.5">点击快速填入常用大模型网关的 Base URL 与常用模型推荐</p>
                    </div>
                  </div>
                  <button
                    type="button"
                    class="flex items-center gap-1.5 h-7.5 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:bg-[var(--bg-surface-raised)] text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--primary-color)]/30 active:scale-95 spring-transition cursor-pointer shadow-2xs"
                    :disabled="aiLoading"
                    @click="loadAiConfig"
                  >
                    <ReloadOutlined :spin="aiLoading" class="text-xs" />
                    <span>{{ aiLoading ? '加载中…' : '重载配置' }}</span>
                  </button>
                </div>

                <div class="flex flex-wrap gap-2 pt-1">
                  <button
                    v-for="preset in aiPresets"
                    :key="preset.name"
                    type="button"
                    class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/40 hover:bg-[var(--primary-color)]/5 spring-transition cursor-pointer shadow-2xs"
                    @click="applyPreset(preset)"
                  >
                    <ApiOutlined class="text-xs" />
                    <span>{{ preset.name }}</span>
                  </button>
                </div>
              </section>

              <!-- 网关与密钥核心配置 -->
              <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5">
                <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                  <div class="flex items-center gap-2.5">
                    <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                      <SafetyCertificateOutlined />
                    </div>
                    <div>
                      <h3 class="text-sm font-bold text-[var(--text-primary)]">API 接口与密钥凭证</h3>
                      <p class="text-xs text-[var(--text-muted)] mt-0.5">配置标准大模型网关协议、通信端点与加密 API 密钥</p>
                    </div>
                  </div>
                  <div class="flex items-center gap-2">
                    <span
                      class="px-2.5 py-1 rounded-full text-[11px] font-semibold border"
                      :class="
                        aiForm.configured
                          ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] border-[var(--primary-color)]/20'
                          : 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20'
                      "
                    >
                      {{ aiForm.configured ? '服务已就绪' : '等待完成填写' }}
                    </span>
                  </div>
                </div>

                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <!-- 协议类型 -->
                  <div>
                    <label class="block text-xs font-semibold text-[var(--text-secondary)] mb-1.5">服务商协议架构</label>
                    <a-select v-model:value="aiForm.provider" :options="providerOptions" class="w-full" size="middle" />
                    <div class="text-[10px] text-[var(--text-muted)] mt-1">兼容通用 OpenAI / Ollama 协议规范</div>
                  </div>

                  <!-- Base URL -->
                  <div>
                    <label class="block text-xs font-semibold text-[var(--text-secondary)] mb-1.5">
                      API 接口服务地址 (Base URL)
                    </label>
                    <a-input
                      v-model:value="aiForm.base_url"
                      placeholder="例如：https://api.deepseek.com/v1 或 https://api.openai.com/v1"
                      size="middle"
                    />
                    <div class="text-[10px] text-[var(--text-muted)] mt-1">需包含版本路径，如 /v1</div>
                  </div>
                </div>

                <!-- API Key -->
                <div class="space-y-1.5 pt-1">
                  <div class="flex items-center justify-between mb-1">
                    <label class="text-xs font-semibold text-[var(--text-secondary)]">API 密钥 (API Key)</label>
                    <span v-if="aiForm.api_key_set && !clearApiKeyFlag" class="text-[11px] text-[var(--primary-color)] font-semibold flex items-center gap-1">
                      <CheckCircleOutlined />
                      <span>密钥已加密存储 ({{ aiForm.api_key }})</span>
                    </span>
                  </div>

                  <div class="flex gap-2">
                    <a-input-password
                      v-model:value="newApiKey"
                      :placeholder="aiForm.api_key_set ? '输入新密钥以覆盖旧密钥，留空保持不变' : '请输入 API 密钥 (例如 sk-...)'"
                      size="middle"
                      class="flex-1"
                    />
                    <button
                      type="button"
                      class="h-8.5 px-3 rounded-xl bg-[var(--primary-color)] text-white text-xs font-bold hover:opacity-90 active:scale-95 disabled:opacity-40 spring-transition cursor-pointer shrink-0 shadow-2xs"
                      :disabled="aiSaving"
                      @click="handleSaveAiConfig"
                    >
                      {{ aiSaving ? '保存中…' : '保存密钥' }}
                    </button>
                    <button
                      v-if="aiForm.api_key_set"
                      type="button"
                      class="h-8.5 px-3 rounded-xl border border-rose-500/20 bg-rose-500/10 text-rose-600 dark:text-rose-400 text-xs font-semibold hover:bg-rose-500/20 active:scale-95 spring-transition cursor-pointer shrink-0"
                      @click="clearApiKeyFlag = !clearApiKeyFlag"
                    >
                      {{ clearApiKeyFlag ? '取消清除' : '清除密钥' }}
                    </button>
                  </div>
                  <div v-if="clearApiKeyFlag" class="text-[11px] text-rose-500 mt-1">
                    保存时将彻底移除数据库中存储的 API Key。
                  </div>
                </div>

                <!-- 连通性测试 -->
                <div class="pt-4 border-t border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-3">
                  <div class="text-xs text-[var(--text-muted)]">
                    支持直接使用当前页面填写的服务地址、密钥与默认模型发起轻量连通性测试，无需先保存。
                  </div>
                  <button
                    type="button"
                    class="flex items-center gap-1.5 h-8 px-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:bg-[var(--bg-surface-raised)] text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 active:scale-95 spring-transition cursor-pointer shadow-2xs"
                    :disabled="aiTesting"
                    @click="handleTestAiConnection"
                  >
                    <ThunderboltOutlined :spin="aiTesting" class="text-xs" />
                    <span>{{ aiTesting ? '正在测试…' : '测试 API 连通性' }}</span>
                  </button>
                </div>

                <!-- 测试结果展示 -->
                <div
                  v-if="aiTestResult"
                  class="p-4 rounded-xl border text-xs flex items-start gap-2.5 spring-transition"
                  :class="
                    aiTestResult.ok
                      ? 'bg-[var(--primary-color)]/10 border-[var(--primary-color)]/30 text-[var(--text-primary)]'
                      : 'bg-rose-500/10 border-rose-500/30 text-rose-700 dark:text-rose-300'
                  "
                >
                  <CheckCircleOutlined v-if="aiTestResult.ok" class="text-base text-[var(--primary-color)] shrink-0 mt-0.5" />
                  <CloseCircleOutlined v-else class="text-base text-rose-500 shrink-0 mt-0.5" />
                  <div>
                    <div class="font-bold">{{ aiTestResult.ok ? '服务连接正常' : '连接测试未通过' }}</div>
                    <div class="mt-0.5">
                      {{ aiTestResult.message }}
                      <span v-if="aiTestResult.model" class="font-mono font-bold"> ({{ aiTestResult.model }})</span>
                    </div>
                  </div>
                </div>
              </section>

              <!-- 多场景模型分配 -->
              <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
                <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                  <div class="flex items-center gap-2.5">
                    <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                      <RobotOutlined />
                    </div>
                    <div>
                      <h3 class="text-sm font-bold text-[var(--text-primary)]">场景模型分配与调度</h3>
                      <p class="text-xs text-[var(--text-muted)] mt-0.5">按任务类型指定各模型名称；留空则自动回落至「默认主模型」</p>
                    </div>
                  </div>
                </div>

                <div class="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <p class="text-[11px] text-[var(--text-muted)]">
                    <template v-if="modelOptions.length">
                      已从服务商读取 {{ modelOptions.length }} 个模型，输入框可直接下拉选择
                    </template>
                    <template v-else>
                      点右侧按钮从服务商读取模型清单，之后就能下拉选择而不是手打名称
                    </template>
                  </p>
                  <button
                    type="button"
                    class="flex items-center gap-1.5 h-7.5 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:bg-[var(--bg-surface-raised)] text-[11px] font-semibold text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 active:scale-95 disabled:opacity-40 spring-transition cursor-pointer shadow-2xs shrink-0"
                    :disabled="modelsLoading"
                    @click="handleFetchModels"
                  >
                    <ReloadOutlined :spin="modelsLoading" />
                    <span>获取模型列表</span>
                  </button>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-1">
                  <div class="space-y-1">
                    <label class="block text-xs font-semibold text-[var(--text-secondary)]">
                      默认主模型 (Default Model) <span class="text-rose-500">*</span>
                    </label>
                    <div class="relative model-picker">
                      <a-auto-complete
                        v-model:value="aiForm.models.default"
                        :options="modelSelectOptions"
                        :filter-option="filterModelOption"
                        placeholder="例如：gpt-4o-mini 或 deepseek-chat"
                        size="middle"
                        class="w-full"
                      />
                      <DownOutlined class="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[10px] text-[var(--text-muted)]" />
                    </div>
                    <div class="text-[10px] text-[var(--text-muted)]">核心调度基准，其他任务未指定时自动回落</div>
                  </div>

                  <div class="space-y-1">
                    <label class="block text-xs font-semibold text-[var(--text-secondary)]">
                      文章深度摘要模型 (Summary)
                    </label>
                    <div class="relative model-picker">
                      <a-auto-complete
                        v-model:value="aiForm.models.summary"
                        :options="modelSelectOptions"
                        :filter-option="filterModelOption"
                        placeholder="留空回落至默认主模型"
                        size="middle"
                        class="w-full"
                      />
                      <DownOutlined class="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[10px] text-[var(--text-muted)]" />
                    </div>
                    <div class="text-[10px] text-[var(--text-muted)]">用于批量研报与单篇深度总结提炼</div>
                  </div>

                  <div class="space-y-1">
                    <label class="block text-xs font-semibold text-[var(--text-secondary)]">
                      AI 伴读与问答模型 (Chat)
                    </label>
                    <div class="relative model-picker">
                      <a-auto-complete
                        v-model:value="aiForm.models.chat"
                        :options="modelSelectOptions"
                        :filter-option="filterModelOption"
                        placeholder="留空回落至默认主模型"
                        size="middle"
                        class="w-full"
                      />
                      <DownOutlined class="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[10px] text-[var(--text-muted)]" />
                    </div>
                    <div class="text-[10px] text-[var(--text-muted)]">用于伴读助手即时流式多轮追问</div>
                  </div>

                  <div class="space-y-1">
                    <label class="block text-xs font-semibold text-[var(--text-secondary)]">
                      向量嵌入模型 (Embedding，用于语义检索)
                    </label>
                    <div class="relative model-picker">
                      <a-auto-complete
                        v-model:value="aiForm.models.embedding"
                        :options="modelSelectOptions"
                        :filter-option="filterModelOption"
                        placeholder="例如：text-embedding-3-small 或 bge-m3"
                        size="middle"
                        class="w-full"
                      />
                      <DownOutlined class="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[10px] text-[var(--text-muted)]" />
                    </div>
                    <div class="text-[10px] text-[var(--text-muted)]">用于知识库文档向量切片与语义检索</div>
                  </div>
                </div>
              </section>

              <!-- 自动化策略与语言 -->
              <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
                <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                  <div class="flex items-center gap-2.5">
                    <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                      <SettingOutlined />
                    </div>
                    <div>
                      <h3 class="text-sm font-bold text-[var(--text-primary)]">AI 伴读偏好与自动化策略</h3>
                      <p class="text-xs text-[var(--text-muted)] mt-0.5">配置全站翻译基准语言、外文标题自动化译文与主题标签</p>
                    </div>
                  </div>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                    <div>
                      <div class="text-xs font-semibold text-[var(--text-primary)]">文章入库时自动翻译外文标题</div>
                      <div class="text-[11px] text-[var(--text-muted)] mt-0.5">在后台静默为外文文章生成母语译文标题</div>
                    </div>
                    <a-switch v-model:checked="aiForm.auto_translate_titles" />
                  </div>

                  <div class="flex items-center justify-between p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]">
                    <div>
                      <div class="text-xs font-semibold text-[var(--text-primary)]">自动抽取文章主题标签</div>
                      <div class="text-[11px] text-[var(--text-muted)] mt-0.5">利用轻量模型抽取 2~4 个语义关键词</div>
                    </div>
                    <a-switch v-model:checked="aiForm.tagging_enabled" data-testid="switch-tagging" />
                  </div>
                </div>

                <!-- 标签抽取的油门。每篇都是一次完整对话请求，一天几千篇全打一遍不划算，
                     所以默认按小时限量；关闭开关后下面三项不再生效。 -->
                <div
                  class="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] p-4 space-y-3.5"
                  :class="aiForm.tagging_enabled ? '' : 'opacity-55'"
                >
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="text-xs font-semibold text-[var(--text-primary)]">标签抽取频率与用量</div>
                    <div class="text-[11px] text-[var(--text-muted)]">
                      当前积压 <span class="font-bold text-[var(--text-primary)]">{{ aiForm.tagging_pending }}</span> 篇待抽取
                    </div>
                  </div>

                  <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <label class="block">
                      <span class="text-[11px] font-medium text-[var(--text-secondary)]">间隔（分钟）</span>
                      <a-input-number
                        v-model:value="aiForm.tagging_interval_minutes"
                        :min="0"
                        :step="10"
                        class="w-full mt-1"
                        size="middle"
                        :disabled="!aiForm.tagging_enabled"
                      />
                      <span class="block text-[10px] text-[var(--text-muted)] mt-1">两次抽取之间至少隔多久，0 = 每轮都跑</span>
                    </label>

                    <label class="block">
                      <span class="text-[11px] font-medium text-[var(--text-secondary)]">每轮最多篇数</span>
                      <a-input-number
                        v-model:value="aiForm.tagging_max_per_run"
                        :min="0"
                        :step="10"
                        class="w-full mt-1"
                        size="middle"
                        :disabled="!aiForm.tagging_enabled"
                      />
                      <span class="block text-[10px] text-[var(--text-muted)] mt-1">一轮里最多花几次请求，0 = 用默认 20 篇</span>
                    </label>

                    <label class="block">
                      <span class="text-[11px] font-medium text-[var(--text-secondary)]">每日上限（篇）</span>
                      <a-input-number
                        v-model:value="aiForm.tagging_daily_limit"
                        :min="0"
                        :step="50"
                        class="w-full mt-1"
                        size="middle"
                        :disabled="!aiForm.tagging_enabled"
                      />
                      <span class="block text-[10px] text-[var(--text-muted)] mt-1">24 小时内最多抽多少篇，0 = 不限</span>
                    </label>
                  </div>

                  <div class="text-[11px] text-[var(--text-muted)] leading-relaxed pt-1 border-t border-[var(--border-subtle)]">
                    按当前设置，一天最多约
                    <span class="font-semibold text-[var(--text-primary)]">
                      {{ taggingDailyEstimate }}
                    </span>
                    篇。积压只会慢慢补，但新文章的标签不是刚需——不影响阅读。
                  </div>
                </div>

                <div class="flex items-center justify-between pt-3 border-t border-[var(--border-subtle)]">
                  <div>
                    <div class="text-xs font-semibold text-[var(--text-primary)]">翻译目标语言</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">文章全文翻译与标题翻译的基准输出语言</div>
                  </div>
                  <a-select v-model:value="aiForm.target_language" :options="languageOptions" class="w-44" size="middle" />
                </div>
              </section>

              <!-- 底部保存触发器 -->
              <div class="flex justify-end pt-2">
                <button
                  type="button"
                  class="rounded-xl bg-[var(--primary-color)] px-6 py-2.5 text-xs font-bold text-white shadow-xs hover:opacity-90 active:scale-95 disabled:opacity-40 spring-transition cursor-pointer flex items-center gap-2"
                  :disabled="aiSaving"
                  @click="handleSaveAiConfig"
                >
                  <ReloadOutlined v-if="aiSaving" class="animate-spin" />
                  <span>{{ aiSaving ? '保存中…' : '保存 AI 配置与调度策略' }}</span>
                </button>
              </div>
            </template>
          </div>

          <!-- 4. 数据与 OPML -->
          <div v-show="activeTab === 'data'" class="space-y-6">
            <!-- OPML 订阅清单迁移 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5">
              <div class="border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <SyncOutlined />
                  </div>
                  <div>
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">OPML 订阅清单迁移与备份</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">导入其它阅读器导出的 OPML 格式订阅树，或将当前 AIRSS 全量订阅导出备份</p>
                  </div>
                </div>
              </div>

              <div class="grid grid-cols-1 md:grid-cols-2 gap-4 pt-1">
                <!-- 上传卡片 -->
                <div class="rounded-xl border-2 border-dashed border-[var(--border-subtle)] p-6 text-center flex flex-col items-center justify-center bg-[var(--bg-surface-sunken)] hover:border-[var(--primary-color)] hover:bg-[var(--primary-color)]/5 transition-all duration-200">
                  <div class="size-11 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-xl mb-2.5">
                    <UploadOutlined />
                  </div>
                  <div class="text-xs font-bold text-[var(--text-primary)] mb-1">导入 OPML 订阅树</div>
                  <div class="text-[11px] text-[var(--text-muted)] mb-3.5">支持通用 .opml 或 .xml 格式文件</div>
                  <a-upload
                    :before-upload="handleOpmlUpload"
                    :show-upload-list="false"
                    accept=".opml,.xml"
                  >
                    <a-button type="primary" size="middle" :loading="importing" class="shadow-2xs">
                      选择文件导入
                    </a-button>
                  </a-upload>
                </div>

                <!-- 导出卡片 -->
                <div class="rounded-xl border border-[var(--border-subtle)] p-6 text-center flex flex-col items-center justify-center bg-[var(--bg-surface-sunken)]">
                  <div class="size-11 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-xl mb-2.5">
                    <DownloadOutlined />
                  </div>
                  <div class="text-xs font-bold text-[var(--text-primary)] mb-1">全量导出备份</div>
                  <div class="text-[11px] text-[var(--text-muted)] mb-3.5">导出包含所有多级分类与订阅节点</div>
                  <a-button size="middle" class="shadow-2xs" @click="handleExportOpml">
                    下载 OPML 文件
                  </a-button>
                </div>
              </div>

              <!-- 导入结果展示 -->
              <div v-if="importResult" class="p-4 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] space-y-2">
                <div class="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
                  <CheckCircleOutlined class="text-[var(--primary-color)]" />
                  <span>导入处理完成</span>
                </div>
                <div class="grid grid-cols-3 gap-3 text-center text-xs">
                  <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                    <div class="text-[var(--primary-color)] font-bold font-mono text-lg">{{ importResult.imported }}</div>
                    <div class="text-[10px] text-[var(--text-muted)] mt-0.5">成功新增</div>
                  </div>
                  <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                    <div class="text-[var(--text-secondary)] font-bold font-mono text-lg">{{ importResult.skipped }}</div>
                    <div class="text-[10px] text-[var(--text-muted)] mt-0.5">已存在跳过</div>
                  </div>
                  <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                    <div class="text-rose-500 font-bold font-mono text-lg">{{ importResult.failed }}</div>
                    <div class="text-[10px] text-[var(--text-muted)] mt-0.5">解析失败</div>
                  </div>
                </div>
              </div>
            </section>

            <!-- 计数重算与维护 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <ReloadOutlined />
                  </div>
                  <div>
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">数据一致性与未读校准</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">扫描数据库全量文章状态，纠偏多端阅读可能造成的微小计数偏差</p>
                  </div>
                </div>
              </div>

              <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-1">
                <div class="text-xs text-[var(--text-secondary)]">
                  当未读计数显示与实际文章列表不一致时，可点击右侧按钮重新校准统计缓存。
                </div>
                <a-button :loading="recomputing" size="middle" class="shrink-0" @click="handleRecomputeCounts">
                  重新校准未读计数
                </a-button>
              </div>
            </section>

            <!-- 存储清理（管理员） -->
            <section
              v-if="isAdmin"
              class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5"
            >
              <div class="border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <DeleteOutlined />
                  </div>
                  <div class="min-w-0 flex-1">
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">存储清理</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">
                      按保留期删除可重抓的正文缓存；收藏、稍后读与已入库知识库的文章永久保留
                    </p>
                  </div>
                  <span class="text-[11px] text-[var(--text-muted)] font-mono shrink-0">
                    当前库 {{ formatBytes(cleanupStats?.db_size_bytes ?? 0) }}
                  </span>
                </div>
              </div>

              <div v-if="cleanupLoading" class="py-6 text-center text-xs text-[var(--text-muted)]">
                正在读取清理配置…
              </div>

              <template v-else>
                <!-- 开关 + 两个保留期 -->
                <div class="space-y-4 pt-1">
                  <div class="flex items-center justify-between gap-4 p-3 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
                    <div class="min-w-0">
                      <div class="text-xs font-bold text-[var(--text-primary)]">自动清理</div>
                      <div class="text-[11px] text-[var(--text-muted)] mt-0.5">
                        开启后每小时随抓取巡检检查一次，也可随时手动触发
                      </div>
                    </div>
                    <a-switch v-model:checked="cleanupForm.enabled" size="small" class="shrink-0" />
                  </div>

                  <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div class="space-y-1.5">
                      <label class="text-xs font-bold text-[var(--text-primary)]">正文缓存保留期</label>
                      <a-select
                        v-model:value="cleanupForm.content_retention_days"
                        :options="contentRetentionOptions"
                        size="middle"
                        class="w-full"
                        :disabled="!cleanupForm.enabled"
                      />
                      <p class="text-[11px] text-[var(--text-muted)] leading-relaxed">
                        只删补抓来的正文（可重新抓取）。订阅源自带的长文与摘要不受影响。
                      </p>
                    </div>
                    <div class="space-y-1.5">
                      <label class="text-xs font-bold text-[var(--text-primary)]">文章保留期</label>
                      <a-select
                        v-model:value="cleanupForm.article_retention_days"
                        :options="retentionOptions"
                        size="middle"
                        class="w-full"
                        :disabled="!cleanupForm.enabled"
                      />
                      <p class="text-[11px] text-[var(--text-muted)] leading-relaxed">
                        连标题一起删除。默认「从不清理」，仅在磁盘吃紧时开启。
                      </p>
                    </div>
                  </div>

                  <!-- 受保护规模提示 -->
                  <div class="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[11px] text-[var(--text-muted)]">
                    <span class="inline-flex items-center gap-1">
                      <SafetyCertificateOutlined class="text-emerald-500" />
                      受保护 {{ cleanupStats?.protected_articles ?? 0 }} 篇（收藏 / 稍后读 / 知识库）
                    </span>
                    <span class="inline-flex items-center gap-1">
                      <ClockCircleOutlined />
                      当前可清理 {{ cleanupStats?.cleanable_contents ?? 0 }} 条正文
                    </span>
                    <span v-if="cleanupStats?.last_run_at" class="inline-flex items-center gap-1">
                      <HistoryOutlined />
                      上次运行 {{ cleanupStats.last_run_at.replace('T', ' ').slice(0, 19) }}
                    </span>
                  </div>

                  <div class="flex flex-wrap items-center gap-2 pt-1">
                    <a-button
                      type="primary"
                      size="middle"
                      :loading="cleanupSaving"
                      class="shadow-2xs"
                      @click="handleSaveCleanup"
                    >
                      保存清理设置
                    </a-button>
                    <a-button size="middle" :loading="cleanupRunning" @click="handlePreviewCleanup">
                      预估清理量
                    </a-button>
                    <a-button
                      danger
                      size="middle"
                      :loading="cleanupRunning"
                      :disabled="(cleanupStats?.cleanable_contents ?? 0) === 0"
                      @click="handleRunCleanup"
                    >
                      立即清理一次
                    </a-button>
                  </div>
                </div>

                <!-- 上次 / 本次结果 -->
                <div
                  v-if="cleanupPreview"
                  class="p-4 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] space-y-2"
                >
                  <div class="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
                    <CheckCircleOutlined class="text-[var(--primary-color)]" />
                    <span>{{ cleanupPreview.dry_run ? '预估结果（未删除任何数据）' : '本次清理结果' }}</span>
                  </div>
                  <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 text-center text-xs">
                    <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                      <div class="text-[var(--primary-color)] font-bold font-mono text-lg">
                        {{ cleanupPreview.dry_run ? cleanupPreview.cleanable_contents : cleanupPreview.contents_deleted }}
                      </div>
                      <div class="text-[10px] text-[var(--text-muted)] mt-0.5">
                        {{ cleanupPreview.dry_run ? '可清理正文' : '已删正文' }}
                      </div>
                    </div>
                    <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                      <div class="text-[var(--text-secondary)] font-bold font-mono text-lg">
                        {{ cleanupPreview.articles_deleted }}
                      </div>
                      <div class="text-[10px] text-[var(--text-muted)] mt-0.5">已删文章</div>
                    </div>
                    <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                      <div class="text-emerald-600 font-bold font-mono text-lg">
                        {{ formatBytes(cleanupPreview.freed_bytes) }}
                      </div>
                      <div class="text-[10px] text-[var(--text-muted)] mt-0.5">释放空间</div>
                    </div>
                    <div class="p-3 rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
                      <div class="text-[var(--text-secondary)] font-bold font-mono text-lg">
                        {{ cleanupPreview.protected_articles }}
                      </div>
                      <div class="text-[10px] text-[var(--text-muted)] mt-0.5">受保护文章</div>
                    </div>
                  </div>
                </div>
              </template>
            </section>

            <!-- 图片缓存（管理员） -->
            <section
              v-if="isAdmin"
              class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-5 space-y-4"
            >
              <div class="flex items-start justify-between gap-4 flex-wrap">
                <div class="space-y-1 min-w-0">
                  <h3 class="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
                    <PictureOutlined class="text-[var(--primary-color)]" />
                    图片缓存代理
                  </h3>
                  <p class="text-xs text-[var(--text-muted)] leading-relaxed max-w-2xl">
                    不少站点做了防盗链，浏览器直连会显示破图。开启后由服务端代为抓取并缓存在本地，
                    正文里的图片会改走本站地址；再次阅读旧文章时即使原文下线也仍能显示。
                  </p>
                </div>
                <a-switch v-model:checked="mediaForm.enabled" size="small" class="shrink-0" />
              </div>

              <div class="flex flex-wrap items-center gap-x-6 gap-y-3 text-xs">
                <label class="flex items-center gap-2">
                  <span class="text-[var(--text-secondary)]">容量上限</span>
                  <a-select
                    v-model:value="mediaForm.max_size_mb"
                    :options="mediaSizeOptions"
                    size="small"
                    class="w-28"
                    :disabled="!mediaForm.enabled"
                  />
                </label>
                <label class="flex items-center gap-2">
                  <span class="text-[var(--text-secondary)]">保留时长</span>
                  <a-select
                    v-model:value="mediaForm.max_age_days"
                    :options="mediaAgeOptions"
                    size="small"
                    class="w-24"
                    :disabled="!mediaForm.enabled"
                  />
                </label>
                <span v-if="mediaStats" class="inline-flex items-center gap-1 text-[var(--text-muted)]">
                  <DatabaseOutlined />
                  已用 {{ formatBytes(mediaStats.used_bytes) }} · {{ mediaStats.file_count }} 个文件
                </span>
              </div>

              <div class="flex flex-wrap items-center gap-2">
                <a-button
                  type="primary"
                  size="middle"
                  :loading="mediaSaving"
                  class="shadow-2xs"
                  @click="handleSaveMedia"
                >
                  保存图片缓存设置
                </a-button>
                <a-button
                  size="middle"
                  :loading="mediaPruning"
                  :disabled="(mediaStats?.file_count ?? 0) === 0"
                  @click="handlePruneMedia"
                >
                  立即回收过期图片
                </a-button>
              </div>
            </section>
          </div>

          <!-- 4.7 高级设置 (管理员) -->
          <div v-show="activeTab === 'advanced' && isAdmin" class="space-y-6">
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="flex items-start justify-between gap-4 border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5 min-w-0">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <ControlOutlined />
                  </div>
                  <div class="min-w-0">
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">实例级设置项</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">
                      由服务端注册表统一登记：类型、默认值、取值范围都以这里为准，改完立即生效
                    </p>
                  </div>
                </div>
                <div class="flex items-center gap-2 shrink-0">
                  <a-button size="small" :disabled="!advancedDirty" @click="handleResetAdvanced">
                    撤销改动
                  </a-button>
                  <a-button
                    type="primary"
                    size="small"
                    :loading="advancedSaving"
                    :disabled="!advancedDirty"
                    @click="handleSaveAdvanced"
                  >
                    保存高级设置
                  </a-button>
                </div>
              </div>

              <div v-if="advancedLoading && advancedItems.length === 0" class="py-8 text-center text-xs text-[var(--text-muted)]">
                正在加载设置项…
              </div>
              <div v-else-if="advancedGroups.length === 0" class="py-8 text-center text-xs text-[var(--text-muted)]">
                没有可在此调整的设置项，请在前面的专属区块中修改
              </div>

              <div v-for="group in advancedGroups" :key="group.key" class="space-y-3">
                <div class="text-[11px] font-bold tracking-wider text-[var(--text-muted)] uppercase">
                  {{ group.label }}
                </div>
                <div class="space-y-2">
                  <div
                    v-for="item in group.items"
                    :key="item.key"
                    class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-4 py-3"
                  >
                    <div class="min-w-0 flex-1">
                      <div class="text-xs font-bold text-[var(--text-primary)]">{{ item.label }}</div>
                      <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {{ item.description }}
                      </div>
                      <div class="mt-1 font-mono text-[10px] text-[var(--text-muted)]/70">
                        {{ item.key }} · 默认 {{ item.default }}
                      </div>
                    </div>
                    <div class="shrink-0">
                      <a-switch
                        v-if="item.kind === 'bool'"
                        v-model:checked="advancedDraft[item.key] as boolean"
                        size="small"
                      />
                      <a-input-number
                        v-else-if="item.kind === 'int'"
                        v-model:value="advancedDraft[item.key] as number"
                        size="small"
                        class="w-32"
                        v-bind="advancedRange(item)"
                        :precision="0"
                      />
                      <a-input-number
                        v-else-if="item.kind === 'float'"
                        v-model:value="advancedDraft[item.key] as number"
                        size="small"
                        class="w-32"
                        v-bind="advancedRange(item)"
                        :step="0.01"
                      />
                      <a-input
                        v-else-if="item.kind === 'str'"
                        v-model:value="advancedDraft[item.key] as string"
                        size="small"
                        class="w-56"
                      />
                    </div>
                  </div>
                </div>
              </div>
            </section>
          </div>

          <!-- 5. 用户与权限 (管理员) -->
          <div v-show="activeTab === 'users' && isAdmin" class="space-y-6">
            <!-- 概览与开关 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="flex items-center justify-between">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <TeamOutlined />
                  </div>
                  <div>
                    <h3 class="text-sm font-bold text-[var(--text-primary)]">用户注册策略</h3>
                    <p class="text-xs text-[var(--text-muted)] mt-0.5">控制是否开放访客自主注册账号，或仅限管理员后台手动录入</p>
                  </div>
                </div>
                <div class="flex items-center gap-3">
                  <span
                    class="text-xs font-semibold px-2.5 py-1 rounded-full border"
                    :class="
                      openRegisterSwitch
                        ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] border-[var(--primary-color)]/20'
                        : 'bg-slate-500/10 text-[var(--text-muted)] border-slate-500/20'
                    "
                  >
                    {{ openRegisterSwitch ? '开放注册中' : '已关闭注册' }}
                  </span>
                  <a-switch
                    v-model:checked="openRegisterSwitch"
                    @change="(val: any) => handleToggleRegistration(val)"
                  />
                </div>
              </div>
            </section>

            <!-- 用户列表 -->
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div>
                  <h3 class="text-sm font-bold text-[var(--text-primary)]">
                    系统用户名录 ({{ users.length }})
                  </h3>
                  <p class="text-xs text-[var(--text-muted)] mt-0.5">管理系统内的注册用户账号、显示昵称与权限角色</p>
                </div>
                <div class="flex items-center gap-2">
                  <a-button size="small" :loading="adminLoading" @click="loadAdminUsers">
                    <template #icon><ReloadOutlined /></template>
                    刷新
                  </a-button>
                  <a-button type="primary" size="small" @click="modalVisible = true">
                    <template #icon><UserAddOutlined /></template>
                    创建用户
                  </a-button>
                </div>
              </div>

              <a-table
                :data-source="users"
                :columns="userColumns"
                :row-key="(r: User) => r.id"
                :pagination="{ pageSize: 10 }"
                size="small"
              >
                <template #bodyCell="{ column, record }">
                  <template v-if="column.key === 'email'">
                    <div class="font-medium text-[var(--text-primary)]">{{ record.email }}</div>
                    <div v-if="record.display_name" class="text-xs text-[var(--text-muted)]">
                      {{ record.display_name }}
                    </div>
                  </template>
                  <template v-else-if="column.key === 'role'">
                    <span
                      class="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold border leading-tight"
                      :class="
                        record.role === 'admin'
                          ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] border-[var(--primary-color)]/20'
                          : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border-[var(--border-subtle)]'
                      "
                    >
                      {{ record.role === 'admin' ? '管理员 (Admin)' : '普通成员' }}
                    </span>
                  </template>
                </template>
              </a-table>
            </section>
          </div>

          <!-- 6. 系统与关于 -->
          <div v-show="activeTab === 'about'" class="space-y-6">
            <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <InfoCircleOutlined />
                  </div>
                  <div>
                    <div class="font-bold text-sm text-[var(--text-primary)]">AIRSS 智能阅读系统</div>
                    <div class="text-[11px] text-[var(--text-muted)] mt-0.5">Version 0.2.0 · 生产级发布版</div>
                  </div>
                </div>
              </div>

              <p class="text-xs text-[var(--text-secondary)] leading-relaxed">
                AIRSS 是一款集成 AI 智能语义分析、双模全文沉浸阅读与现代工业级自然流式排版的 RSS 阅读系统。采用统一的设计规范、响应式卡片流与无级排版微调渲染技术。
              </p>

              <div class="pt-3 border-t border-[var(--border-subtle)] text-xs text-[var(--text-muted)] flex flex-wrap justify-between gap-2">
                <span>UI 框架：Ant Design Vue 4.x + Tailwind 4</span>
                <span>核心特性：AI 简报提炼 · 全文深度分析 · 跨平台字体增强</span>
              </div>
            </section>
          </div>
        </div>
      </main>
    </div>

    <!-- 创建用户弹窗 -->
    <a-modal
      v-model:open="modalVisible"
      title="创建新用户"
      :confirm-loading="submittingUser"
      @ok="handleCreateUser"
    >
      <div class="space-y-4 py-2">
        <div>
          <label class="block text-xs font-semibold text-[var(--text-secondary)] mb-1">电子邮箱 *</label>
          <a-input v-model:value="newUserForm.email" placeholder="user@example.com" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-[var(--text-secondary)] mb-1">初始密码 *</label>
          <a-input-password v-model:value="newUserForm.password" placeholder="至少 6 位字符" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-[var(--text-secondary)] mb-1">显示昵称 (可选)</label>
          <a-input v-model:value="newUserForm.display_name" placeholder="例如：Alex" />
        </div>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
/* 桌面端竖向导航固定 190px；移动端切到 top 后由 antd 自行横向排布（靠 :tab-position 切换）。
   这里用媒体查询限定 min-width，避免 390 宽下 190px 侧栏把内容压到溢出。 */
@media (min-width: 1024px) {
  :deep(.settings-tabs-custom.ant-tabs-left .ant-tabs-nav) {
    min-width: 190px;
  }
}
:deep(.settings-tabs-custom .ant-tabs-tab) {
  padding: 12px 16px;
  border-radius: var(--radius-lg);
  transition: color var(--duration-normal) var(--ease-out),
    background-color var(--duration-normal) var(--ease-out),
    box-shadow var(--duration-normal) var(--ease-out);
  color: var(--text-secondary);
}
@media (min-width: 1024px) {
  :deep(.settings-tabs-custom.ant-tabs-left .ant-tabs-tab) {
    margin-bottom: 8px !important;
  }
}
:deep(.settings-tabs-custom .ant-tabs-tab:hover) {
  color: var(--text-primary);
  background: var(--bg-surface-sunken);
}
:deep(.settings-tabs-custom .ant-tabs-tab-active) {
  /* rgba(var(--primary-color), ...) 对 hex 色值无效，改用 color-mix 走语义色 */
  background: color-mix(in srgb, var(--primary-color) 12%, transparent) !important;
  color: var(--primary-color) !important;
  font-weight: 600;
  box-shadow: var(--shadow-sm);
}
/* 模型名普遍很长（厂商/模型:tag），右侧要给箭头留位置。
   antd 的搜索框是绝对定位靠 inset-inline-end 撑宽的，改 input 的 padding 无效。 */
.model-picker :deep(.ant-select-selection-search) {
  inset-inline-end: 30px;
}
</style>
