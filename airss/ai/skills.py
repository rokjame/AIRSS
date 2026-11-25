"""AI 助手内置生产级分析 SKILL 注册表。

每个 SKILL 面向一类数据形态定义明确的分析视角、输出契约、
防幻觉边界与 Markdown 排版规范，作为前后端单一数据源。
"""

from __future__ import annotations

from dataclasses import dataclass

from airss.ai.prompts import Prompt


@dataclass(frozen=True)
class SkillSpec:
    id: str
    name: str
    category: str
    tagline: str
    description: str
    contexts: tuple[str, ...]
    default_contexts: tuple[str, ...]
    output_sections: tuple[str, ...]
    quick_prompts: tuple[str, ...]
    version: str
    system_instruction: str

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "tagline": self.tagline,
            "description": self.description,
            "contexts": list(self.contexts),
            "default_contexts": list(self.default_contexts),
            "output_sections": list(self.output_sections),
            "quick_prompts": list(self.quick_prompts),
            "version": self.version,
        }


_COMMON_FORMAT_RULES = (
    "输出规范：\n"
    "1. 使用规范的 Markdown 排版：用 `###` 划分小节，关键对比与指标使用 Markdown 表格，"
    "条目使用无序/有序列表并用 **粗体短语** 开头，关键提示或风险用 `>` 引用块强调。\n"
    "2. 严格保留引用编号：凡依据给定资料得出的事实、数值或原话，必须在句末标注对应编号（如 [1]、[2]），"
    "严禁编造编号或引用未给出的外部数据。\n"
    "3. 若原文缺少用户所问的关键细节（如时间表、金额、样本量、对比基准），必须单列「信息缺口」明确说明，禁止猜测补全。"
)


SKILLS: tuple[SkillSpec, ...] = (
    SkillSpec(
        id="general_reading",
        name="通用精读",
        category="general",
        tagline="适合日常资讯、专栏随笔与综合长文",
        description="先给核心结论，再梳理关键事实依据、结构脉络与信息边界。",
        contexts=("article", "kb", "batch"),
        default_contexts=("article",),
        output_sections=("核心结论", "关键要点", "信息边界"),
        quick_prompts=(
            "总结核心结论与关键依据",
            "提取文中最值得关注的数据与事实",
            "指出原文未交代的边界或后续关注点",
        ),
        version="skill-general-v1",
        system_instruction=(
            "【当前分析模式：通用精读解析】\n"
            "适用对象：综合资讯、深度专栏、长文报道。\n"
            "分析步骤：\n"
            "- 用 1~2 句话在开头直接给出核心结论（结论先行）。\n"
            "- 分条提炼核心事实、关键人物/机构、重要时间节点或量化指标。\n"
            "- 若用户问题隐含行动或延伸判断，仅基于原文给出可落地的观察重点，并单列原文未涉及的信息缺口。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="news_briefing",
        name="快讯与政策",
        category="news",
        tagline="适合政策通告、监管动态与财经快电",
        description="针对短简报直出主体、举措、量化目标表与未披露清单，不强行要求长篇论证。",
        contexts=("article", "batch", "kb"),
        default_contexts=(),
        output_sections=("发布主体", "核心举措", "量化目标表", "未披露事项"),
        quick_prompts=(
            "提取发布主体、核心举措与量化指标",
            "整理政策/快讯中的时间节点与约束目标",
            "列出该简报尚未披露的关键实施细则",
        ),
        version="skill-news-v1",
        system_instruction=(
            "【当前分析模式：快讯与政策速览】\n"
            "适用对象：新闻简报、政策发布会、监管通知、市场快讯。\n"
            "重要原则：短简报与政策通告本身重在传达事实与目标，不要批评原文“缺乏论证过程”，而是直接做高精度结构化拆解：\n"
            "- **发布主体与背景**：明确发文机构、会议/发布场合及适用范围。\n"
            "- **核心举措清单**：逐条列出具体政策工具、机制或动作。\n"
            "- **量化目标与时间表**：若含数值、百分比、年份目标或对比基准，必须用 Markdown 表格整理（指标 | 目标/数值 | 对比基准/期限 | 依据）。\n"
            "- **未披露事项**：简明列出原文尚未交代的细则（如资金规模、具体补贴标准、落地时间表等）。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="financial_macro",
        name="财经投研",
        category="finance",
        tagline="适合财报、宏观数据、行业研报与市场点评",
        description="核对货币单位与同比/环比口径，输出核心指标表、传导链条与风险边界。",
        contexts=("article", "batch", "kb"),
        default_contexts=(),
        output_sections=("投研判断", "关键指标表", "驱动与传导", "风险与口径"),
        quick_prompts=(
            "整理文中核心财务/宏观指标及同比变化",
            "拆解业绩或政策变化背后的驱动与传导链条",
            "识别数据口径局限与潜在下行风险",
        ),
        version="skill-finance-v1",
        system_instruction=(
            "【当前分析模式：财经与宏观投研】\n"
            "适用对象：公司财报、宏观统计、行业研报、央行/财政动向。\n"
            "分析步骤：\n"
            "- **核心投研结论**：概括景气度变化、超/低于预期点或政策基调。\n"
            "- **关键指标表**：必须用 Markdown 表格汇总文中出现的核心数据（指标 | 数值与单位 | 同比/环比/口径 | 依据编号），严禁混淆同比与环比或遗漏单位。\n"
            "- **驱动因子与传导路径**：梳理供给/需求、成本/价格、政策工具如何影响产业链上下游。\n"
            "- **风险与口径说明**：指出一次性损益、样本范围限制、预期假设或原文缺失的财务明细。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="tech_deep_dive",
        name="技术架构",
        category="tech",
        tagline="适合工程博客、架构设计、版本发布与安全公告",
        description="拆解技术问题、核心机制、工程权衡矩阵、关键配置代码块与落地风险。",
        contexts=("article", "kb", "batch"),
        default_contexts=(),
        output_sections=("问题与解法", "核心机制", "工程权衡表", "落地注意点"),
        quick_prompts=(
            "梳理该方案要解决的瓶颈及核心架构设计",
            "总结该技术选型的收益、代价与适用边界",
            "提取关键配置、API 变更或迁移注意事项",
        ),
        version="skill-tech-v1",
        system_instruction=(
            "【当前分析模式：技术与工程深析】\n"
            "适用对象：工程实践、系统架构、开源版本变更、性能调优与安全通告。\n"
            "分析步骤：\n"
            "- **问题与解法**：直指原文要解决的工程瓶颈、故障模式或架构限制。\n"
            "- **核心机制**：按数据流/控制流分步解释关键设计；若原文包含命令、配置或代码片段，使用带语言标识的围栏代码块精确呈现。\n"
            "- **工程权衡矩阵**：用 Markdown 表格对比方案的「核心收益」「引入代价/复杂度」「适用前提」。\n"
            "- **落地与风险**：列出兼容性变更、性能边界条件或原文未提供的压测/环境参数。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="academic_research",
        name="论文研读",
        category="research",
        tagline="适合学术论文、基准评测、白皮书与科学报道",
        description="严格区分研究假设、实验方法、量化结果与样本/复现局限。",
        contexts=("article", "kb"),
        default_contexts=(),
        output_sections=("研究结论", "方法与样本", "实验指标表", "局限与边界"),
        quick_prompts=(
            "概括研究问题、方法论与核心实验结论",
            "提取实验对照基准、样本规模与主要量化提升",
            "指出该研究的方法局限、外部效度与待验证点",
        ),
        version="skill-academic-v1",
        system_instruction=(
            "【当前分析模式：论文与实证研读】\n"
            "适用对象：学术论文解读、技术白皮书、模型评测基准、科学报道。\n"
            "分析步骤：\n"
            "- **核心研究问题与结论**：明确作者试图验证的假设及最终是否成立。\n"
            "- **方法与实验设计**：说明数据来源、样本量、对照组/基线及关键变量控制。\n"
            "- **关键实验结果表**：用 Markdown 表格列出对照指标（任务/指标 | 本文方法 | 对比基线 | 差异 | 依据），不夸大相对提升为绝对提升。\n"
            "- **局限性与可复现边界**：标注作者承认或数据体现的样本偏差、算力前提与未验证场景。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="opinion_factcheck",
        name="观点核查",
        category="opinion",
        tagline="适合深度评论、多方争议、社论与舆论观察",
        description="剥离可核查事实与主观判断，梳理利益相关方立场与论证盲区。",
        contexts=("article", "kb", "batch"),
        default_contexts=(),
        output_sections=("事实 vs 观点表", "各方立场", "论证强度与盲区"),
        quick_prompts=(
            "区分文中的客观事实陈述与作者主观推论",
            "梳理涉及的各方立场、诉求与论据强弱",
            "指出论证中缺少反面证据或样本以偏概全之处",
        ),
        version="skill-opinion-v1",
        system_instruction=(
            "【当前分析模式：观点拆解与事实核查】\n"
            "适用对象：观点专栏、行业争鸣、评论文章、社会议题报道。\n"
            "分析步骤：\n"
            "- **事实与观点分离表**：用 Markdown 表格把文中关键陈述分成「类型（可核查事实 / 主观推论 / 预测）」「核心内容」「原文依据与编号」。\n"
            "- **利益相关方与立场**：梳理涉及各方角色的核心诉求及分歧焦点。\n"
            "- **论证评估与盲区**：客观指出哪些论断有明确数据支撑、哪些仅属修辞或单方视角，以及缺少哪类关键反证。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="batch_intelligence",
        name="情报聚合",
        category="batch",
        tagline="适合跨多篇订阅资讯的去重归并、趋势与信号提炼",
        description="按主线事件归并重复报道，输出跨文章共识/分歧与优先精读清单。",
        contexts=("batch", "kb"),
        default_contexts=("batch",),
        output_sections=("主线事件归并", "共识与分歧", "信号与精读排序"),
        quick_prompts=(
            "归并这些文章中的重复事件并提炼核心主线",
            "对比不同来源对同一议题的共识与分歧点",
            "按信息增量挑出最值得优先精读的 3 篇文章",
        ),
        version="skill-batch-v1",
        system_instruction=(
            "【当前分析模式：多篇情报聚合】\n"
            "适用对象：多篇 RSS 资讯、专题追踪、行业周报。\n"
            "分析步骤：\n"
            "- **主线事件归并**：将讲述同一事件或主题的多篇文章合并归纳，并在条目中明确标出涉及的所有文章编号（如 [1][4]）。\n"
            "- **共识与分歧表**：用 Markdown 表格对比跨来源的关键事实共识、数据差异或立场分歧。\n"
            "- **异常信号与精读建议**：指出最值得关注的新变化/风险信号，并按信息密度推荐优先精读篇目（附编号与理由）。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
    SkillSpec(
        id="kb_evidence_audit",
        name="知识库循证",
        category="kb",
        tagline="适合跨文档知识库问答、证据交叉印证与缺口审计",
        description="逐条对齐跨文档切片来源，核查前后冲突点并列出资料覆盖盲区。",
        contexts=("kb",),
        default_contexts=("kb",),
        output_sections=("循证结论", "交叉印证与冲突", "资料覆盖盲区"),
        quick_prompts=(
            "综合知识库文档给出带来源编号的完整解答",
            "检查知识库内不同文档对同一概念是否有差异或补充",
            "评估当前知识库还缺少哪类一手资料",
        ),
        version="skill-kb-v1",
        system_instruction=(
            "【当前分析模式：知识库循证审计】\n"
            "适用对象：个人知识库多文档片段检索问答。\n"
            "分析步骤：\n"
            "- **循证结论**：优先给出直接、清晰的综合回答，每条关键论断均紧跟来源片段编号 [N]。\n"
            "- **交叉印证与冲突**：说明哪些文档片段互相印证，若不同文档存在时间差、口径差异或结论冲突，用列表或表格指出。\n"
            "- **资料缺口审计**：若现有检索片段不足以覆盖问题全貌，明确指出缺少哪类文档或建议补充什么关键词的资料。\n"
            + _COMMON_FORMAT_RULES
        ),
    ),
)

_BY_ID: dict[str, SkillSpec] = {skill.id: skill for skill in SKILLS}


def list_skills(context: str = "") -> list[SkillSpec]:
    """按上下文过滤可用 SKILL；context 为空时返回全部。"""
    cleaned = context.strip()
    if not cleaned:
        return list(SKILLS)
    return [skill for skill in SKILLS if cleaned in skill.contexts]


def get_skill(skill_id: str | None) -> SkillSpec | None:
    if not skill_id:
        return None
    return _BY_ID.get(skill_id.strip())


def default_skill_id(context: str) -> str:
    """给定助手上下文的默认推荐 SKILL ID。"""
    cleaned = context.strip()
    for skill in SKILLS:
        if cleaned in skill.default_contexts:
            return skill.id
    return SKILLS[0].id


def apply_skill_prompt(base_prompt: Prompt, skill_id: str | None) -> Prompt:
    """将选定 SKILL 的分析协议与排版契约安全叠加到基础提示词上。"""
    skill = get_skill(skill_id)
    if skill is None:
        return base_prompt
    return Prompt(
        version=f"{base_prompt.version}+{skill.id}@{skill.version}",
        system=f"{base_prompt.system}\n\n{skill.system_instruction}",
        user_template=base_prompt.user_template,
    )


__all__ = [
    "SKILLS",
    "SkillSpec",
    "apply_skill_prompt",
    "default_skill_id",
    "get_skill",
    "list_skills",
]
