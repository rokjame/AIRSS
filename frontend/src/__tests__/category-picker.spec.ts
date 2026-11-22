import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import CategoryPicker from '../components/CategoryPicker.vue'

const SUGGESTIONS = ['技术', '技术/AI', '技术/AI/大模型', '读书', '新闻']

function mountPicker(modelValue = '') {
  return mount(CategoryPicker, {
    props: { modelValue, suggestions: SUGGESTIONS, testid: 'cat' },
  })
}

describe('CategoryPicker', () => {
  it('聚焦时列出全部已有分类，供直接挑选', async () => {
    const wrapper = mountPicker()
    await wrapper.get('input').trigger('focus')

    const items = wrapper.findAll('[role="option"]')
    expect(items).toHaveLength(SUGGESTIONS.length)
    expect(items.map((item) => item.text())).toEqual(SUGGESTIONS)
  })

  it('点候选项就把路径填进输入框并收起列表', async () => {
    const wrapper = mountPicker()
    await wrapper.get('input').trigger('focus')
    await wrapper.findAll('[role="option"]')[1]!.trigger('mousedown')

    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['技术/AI'])
    expect(wrapper.findAll('[role="option"]')).toHaveLength(0)
  })

  it('打字时按包含关系过滤，并把手打的新路径排在最后', async () => {
    const wrapper = mountPicker()
    const input = wrapper.get('input')
    await input.trigger('focus')
    await input.setValue('技术/AI/大模型/评测')
    // 真实用法里 v-model 会把输入同步回 props，这里手动补上那一步
    await wrapper.setProps({ modelValue: '技术/AI/大模型/评测' })

    const texts = wrapper.findAll('[role="option"]').map((item) => item.text().replace(/\s/g, ''))
    // 前面是命中的已有分类，最后一项是这条新路径
    expect(texts.at(-1)).toBe('新建「技术/AI/大模型/评测」')
    expect(texts.slice(0, -1).every((text) => text.includes('技术/AI'))).toBe(true)
  })

  it('已填着分类时聚焦仍列出全部候选，能改到别的分组', async () => {
    const wrapper = mountPicker('技术/AI')
    await wrapper.get('input').trigger('focus')

    const texts = wrapper.findAll('[role="option"]').map((item) => item.text())
    expect(texts).toEqual(SUGGESTIONS)
  })

  it('没动键盘时即使值不是已有分类，也不摆出「新建」这一行', async () => {
    const wrapper = mountPicker('读书')
    await wrapper.get('input').trigger('focus')

    const texts = wrapper.findAll('[role="option"]').map((item) => item.text())
    expect(texts).toEqual(SUGGESTIONS)
    expect(texts.some((text) => text.includes('新建'))).toBe(false)
  })

  it('选完一项后再点输入框，候选列表能重新打开', async () => {
    const wrapper = mountPicker()
    const input = wrapper.get('input')
    await input.trigger('focus')
    await wrapper.findAll('[role="option"]')[1]!.trigger('mousedown')
    expect(wrapper.findAll('[role="option"]')).toHaveLength(0)

    // 此时输入框仍有焦点，不会再有 focus 事件，只能靠 click 打开
    await wrapper.setProps({ modelValue: '技术/AI' })
    await input.trigger('click')

    const texts = wrapper.findAll('[role="option"]').map((item) => item.text())
    expect(texts).toEqual(SUGGESTIONS)
  })

  it('下方向键与回车配合可以纯键盘选', async () => {
    const wrapper = mountPicker()
    const input = wrapper.get('input')
    await input.trigger('focus')
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['技术/AI'])
  })

  it('列表收起时空输入不应吞掉回车，让表单正常提交', async () => {
    const wrapper = mountPicker()
    const input = wrapper.get('input')
    await input.trigger('focus')
    await input.trigger('keydown', { key: 'Escape' })
    await input.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  it('Escape 收起候选列表', async () => {
    const wrapper = mountPicker()
    const input = wrapper.get('input')
    await input.trigger('focus')
    expect(wrapper.findAll('[role="option"]').length).toBeGreaterThan(0)

    await input.trigger('keydown', { key: 'Escape' })
    expect(wrapper.findAll('[role="option"]')).toHaveLength(0)
  })

  it('没有已有分类时，打字会摆出正在输入的新路径', async () => {
    const wrapper = mount(CategoryPicker, {
      props: { modelValue: '新分类', suggestions: [] },
    })
    const input = wrapper.get('input')
    await input.trigger('focus')
    await input.setValue('新分类')
    await wrapper.setProps({ modelValue: '新分类' })

    const texts = wrapper.findAll('[role="option"]').map((item) => item.text().replace(/\s/g, ''))
    expect(texts).toEqual(['新建「新分类」'])
  })
})
