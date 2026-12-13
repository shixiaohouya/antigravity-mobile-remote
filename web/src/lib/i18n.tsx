import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export type Lang = "zh" | "en";
export type LangPref = "auto" | "zh" | "en";

const LANG_PREF_KEY = "agy_mobile_lang_pref_v1";

export function detectBrowserLang(): Lang {
  try {
    const primary =
      (Array.isArray(navigator.languages) && navigator.languages[0]) ||
      navigator.language ||
      "zh";
    return /^zh\b/i.test(primary) ? "zh" : "en";
  } catch {
    return "zh";
  }
}

export function getStoredLangPref(): LangPref {
  try {
    const raw = localStorage.getItem(LANG_PREF_KEY);
    if (raw === "zh" || raw === "en" || raw === "auto") return raw;
  } catch {
    // ignore
  }
  return "auto";
}

export function resolveLang(pref: LangPref = getStoredLangPref()): Lang {
  return pref === "auto" ? detectBrowserLang() : pref;
}

export function getActiveLang(): Lang {
  return resolveLang(getStoredLangPref());
}

const ZH_MESSAGES = {
  // Meta & Brand
  "app.title": "AGY 遥控 · Antigravity",
  "app.brand_home": "AGY 遥控",
  "app.brand_pair": "Antigravity 手机遥控",
  "app.brand_pair_sub": "私人设备加密绑定",

  // Connection
  "conn.lan": "局域网",
  "conn.remote": "在线",
  "conn.reconnecting": "重连中",
  "conn.mac_default": "Mac 桌面端",
  "conn.desktop_connected": "桌面端已联通",
  "conn.local_log_only": "仅本地日志模式",
  "conn.bonjour_label": "局域网固定：",
  "conn.lan_label": "当前 Wi-Fi：",

  // Language switcher
  "lang.title": "界面语言",
  "lang.subtitle": "支持跟随系统自动识别或随时一键切换",
  "lang.auto": "自动",
  "lang.zh": "中文",
  "lang.en": "EN",
  "lang.switch_aria": "切换为英文界面",
  "lang.switched_toast": "已切换为中文界面",

  // Home header & controls
  "home.refresh_aria": "刷新桌面会话",
  "home.new": "新建",
  "home.search_placeholder": "搜索会话…",
  "home.search_clear_aria": "清空搜索",
  "home.view_tablist_aria": "列表排列方式",
  "home.view_projects": "按项目",
  "home.view_recent": "按时间",
  "home.install_title": "安装到主屏幕",
  "home.install_sub": "像原生应用一样全屏运行并支持系统返回键",
  "home.install_btn": "安装",
  "home.installed_ok": "已添加到主屏幕",
  "home.update_banner": "检测到新版本，点此直接更新（无需划掉 App）",
  "home.update_reload": "更新并重载",
  "home.unpair": "退出绑定",

  // Home settings (Push & Biometric Lock)
  "settings.push_title": "锁屏系统推送通知",
  "settings.push_sub": "任务完成/审批直推 iPhone 横幅（需 HTTPS 主屏幕）",
  "settings.push_sub_android": "任务完成/审批推送通知，需HTTPS与FCM通道",
  "settings.push_test": "测试",
  "settings.faceid_title": "Face ID 应用锁",
  "settings.faceid_title_android": "生物识别应用锁",
  "settings.faceid_sub": "重开或切后台返回自动刷脸解锁（需 HTTPS）",
  "settings.faceid_sub_android": "重开或切后台返回自动指纹或面容解锁，需HTTPS",
  "settings.status_busy": "处理中…",
  "settings.status_verifying": "验证中…",
  "settings.status_on": "已开启",
  "settings.status_enable": "开启",

  // Pull to refresh
  "pull.syncing": "正在同步最新会话…",
  "pull.release": "松手立即刷新",
  "pull.down": "下拉增量刷新",

  // Home sections & rows
  "home.pinned_title": "置顶与星标（{count}）",
  "home.swipe_hint": "左滑快速管理",
  "home.state_running": "运行中",
  "home.state_error_unread": "运行异常未读",
  "home.state_done_unread": "已完成未读",
  "home.group_running": "项目内有会话正在运行",
  "home.group_error_unread": "项目内有运行异常未读",
  "home.group_done_unread": "项目内有已完成未读",
  "home.manage_conv_aria": "管理会话 {title}",
  "home.new_in_project_aria": "在 {project} 中新建会话",
  "home.expand_project_aria": "展开项目会话",
  "home.collapse_project_aria": "折叠项目会话",
  "home.loading_projects_aria": "正在加载项目列表",
  "home.loading_convs_aria": "正在加载会话列表",
  "home.empty_projects_search": "没有匹配的项目或会话",
  "home.empty_projects_syncing": "正在同步桌面端项目列表…",
  "home.empty_projects_search_hint": "换个关键词试试",
  "home.empty_projects_new_hint": "也可以点右上角“新建”直接发指令给电脑",
  "home.clear_search": "清空搜索",
  "home.empty_convs_search": "没有匹配的会话",
  "home.empty_convs_syncing": "正在同步桌面端会话…",
  "home.loading_all_convs": "正在加载全部会话…",
  "home.collapse_to_3": "收起至最近 3 个",
  "home.expand_more": "展开更多（还有 {count} 个会话）",
  "home.other_chats": "其他会话",
  "home.desktop_chat": "桌面端会话",

  // Home action sheet
  "action.close_aria": "关闭会话管理",
  "action.rename_placeholder": "输入新的会话标题…",
  "action.cancel": "取消",
  "action.save_title": "保存标题",
  "action.unpin": "取消置顶",
  "action.pin_top": "置顶到首页最上方",
  "action.unstar": "取消星标",
  "action.star": "标为星标会话",
  "action.rename": "重命名会话",
  "action.archive_confirm": "再点一次确认归档隐藏（可在桌面端恢复）",
  "action.archive": "归档隐藏此会话",

  // Swipeable row
  "swipe.release_archive": "松手归档",
  "swipe.unpin": "取消置顶",
  "swipe.pin": "置顶",
  "swipe.archive": "归档",

  // Pairing view
  "pair.default_device": "我的 iPhone",
  "pair.qr_expired": "二维码已失效，请输入 6 位 PIN 码",
  "pair.pin_invalid": "请输入 Mac 终端显示的 6 位数字配对码",
  "pair.failed": "配对失败，请检查配对码是否过期",
  "pair.pin_label": "6 位配对 PIN 码（查看 Mac 终端输出）",
  "pair.pin_placeholder": "例如 931906",
  "pair.device_label": "设备备注名",
  "pair.submitting": "正在安全绑定…",
  "pair.submit": "绑定并进入控制台",
  "pair.footer": "仅直连您本人的 Mac 桌面端 Antigravity，绑定后可点击 Safari 底部“分享 → 添加到主屏幕”获得原生体验。",
  "pair.footer_android": "仅直连您本人的Mac桌面端Antigravity，绑定后可点击浏览器右上角菜单“添加到主屏幕”或“安装应用”获得原生全屏体验。",

  // Chat view
  "chat.back": "列表",
  "chat.refresh_aria": "刷新当前对话",
  "chat.synced_toast": "已同步最新对话",
  "chat.reconnecting_desc": "正在无感重连（Wi-Fi / 5G 自动切换）…",
  "chat.connected_desc": "Wi-Fi 与 5G 无感自动切换 · 无需划掉 App",
  "chat.update_reload_app": "更新并重载 App",
  "chat.pinned": "已置顶",
  "chat.pin": "置顶",
  "chat.starred": "已星标",
  "chat.star": "星标",
  "chat.rename": "重命名",
  "chat.save": "保存",
  "chat.update_banner": "检测到新版本，点此立即更新",
  "chat.loading_older": "正在加载更早记录…",
  "chat.load_older": "加载更早记录",
  "chat.load_older_count": "（还有约 {count} 步）",
  "chat.load_older_failed": "加载更早记录失败，请稍后重试",
  "chat.loading_content_aria": "正在加载会话内容",
  "chat.empty": "暂无消息记录，在下方输入即可指挥桌面端运行",
  "chat.empty_cta": "开始输入指令",
  "chat.steps_ran": "执行了{count}个步骤",
  "chat.steps_ran_one": "执行了1个步骤",
  "chat.steps_and_notes": "已合并{notes}条进度 · {steps}步",
  "chat.notes_only": "已合并{notes}条中间进度",
  "chat.notes_only_one": "已合并1条中间进度",
  "chat.notes_heading": "中间进度 · {count}条",
  "chat.show_all_steps": "展开全部{count}条明细",
  "chat.hide_all_steps": "收起明细",
  "chat.show_all_notes": "展开全部{count}条进度",
  "chat.hide_all_notes": "收起进度",
  "chat.expand_note": "展开全文",
  "chat.collapse_note": "收起",
  "chat.noise_folded": "已折叠{count}项状态与等待",
  "chat.thinking_parts_count": "{count}段",
  "chat.show_earlier_thinking": "显示更早的{count}段思考",
  "chat.hide_earlier_thinking": "仅看最近思考",
  "chat.view_thinking": "查看思考过程",
  "chat.copied": "已复制",
  "chat.copy_reply": "复制回复",
  "chat.copy_reply_ok": "已复制，可直接粘贴使用",
  "chat.copy_reply_fail": "复制失败，请长按正文选择复制",
  "chat.quote_reply": "引用",
  "chat.quote_reply_ok": "已引用到输入框",
  "chat.stop_btn": "停止",
  "chat.stop_aria": "停止当前执行",
  "chat.stopping": "正在停止…",
  "chat.stop_sent": "已发送停止指令，工具调用将立即拦截",
  "chat.stop_failed": "发送停止指令失败",
  "chat.reedit_btn": "重新编辑",
  "chat.stop_and_reedit": "停止并重编",
  "chat.recall_reedit": "撤回重编",
  "chat.reedit_loaded": "已载回输入框，修改后可直接重发",
  "chat.reedit_loaded_att": "已载回原文与 {count} 个原附件（零流量复用）",
  "chat.reedit_partial_att": "已载回原文与 {loaded}/{total} 个原附件",
  "chat.reedit_restoring": "正在载回原附件…",
  "chat.search_placeholder": "搜本对话内容…",
  "chat.search_clear_aria": "清空对话搜索",
  "chat.search_prev_aria": "上一处匹配",
  "chat.search_next_aria": "下一处匹配",
  "chat.search_no_match": "无匹配",
  "chat.quick_phrases_title": "常用指令",
  "chat.quick_phrases_manage": "管理",
  "chat.quick_phrases_done": "完成",
  "chat.quick_phrases_add_placeholder": "输入新常用指令…",
  "chat.quick_phrases_add_btn": "添加",
  "chat.quick_phrases_reset": "恢复默认",
  "chat.quick_phrases_limit": "最多保留 {max} 条常用指令",
  "chat.quick_phrases_remove_aria": "删除指令 {text}",
  "chat.copy_doc_ok": "已复制 {label} 全文",
  "chat.copy_doc_fail": "复制失败，可点文件名展开后手动复制",
  "chat.read_doc_fail": "读取文档失败",
  "chat.video_badge": "视频",
  "chat.sending_to_mac": "正在发往 Mac…",
  "chat.delivered_to_mac": "✓ 已送达 Mac，等待桌面端响应",
  "chat.send_failed": "发送失败",
  "chat.send_failed_detail": "发送失败，请检查桌面端状态",
  "chat.retry": "重试",
  "chat.remove": "移除",
  "chat.mac_thinking": "Mac 桌面端正在思考与执行中…",
  "chat.step_n": "第 {count} 步",
  "chat.running": "运行中",
  "chat.subagents_running": "{count} 个子代理运行中",
  "chat.subagents_running_many": "{count} 个子代理运行中",
  "chat.subagent_background": "后台运行中…",
  "chat.waiting_subagents": "等待后台子代理完成…",
  "chat.modified_files": "{count} 个文件改动",
  "chat.modified_files_one": "1 个文件改动",
  "chat.scroll_bottom_aria": "回到最新消息",
  "chat.latest_messages": "最新消息",
  "chat.remove_att_aria": "删除附件",
  "chat.skills_loading": "正在加载电脑技能…",
  "chat.skills_count_hint": "电脑技能（{count} · 上下滑动选择）",
  "chat.skills_browse": "分类展开",
  "chat.composer_placeholder": "发消息给 Mac 桌面端…",
  "chat.composer_queued_placeholder": "当前回合执行中，发送将自动排队…",
  "chat.more_actions_aria": "展开附件与技能工具",
  "chat.model_picker_aria": "切换当前对话模型",
  "chat.model_default": "默认模型",
  "chat.model_switched_toast": "下条消息将切换为 {model}",
  "chat.send_aria": "发送给桌面端",
  "chat.photo_aria": "从相册选择图片或视频",
  "chat.uploading": "上传中…",
  "chat.photo": "相册",
  "chat.photo_menu_sub": "图片与视频",
  "chat.file_aria": "选择本地文件",
  "chat.file": "文件",
  "chat.file_menu_sub": "PDF、文档与代码",
  "chat.skill_aria": "调用电脑 Skill",
  "chat.skill": "技能",
  "chat.skill_menu_sub": "触发桌面端 / 技能",
  "chat.context_short": "上下文",

  // In-chat model picker sheet
  "model_picker.title": "切换对话模型",
  "model_picker.subtitle": "下一条发送的消息将自动按所选模型执行",
  "model_picker.close_aria": "关闭模型选择",
  "model_picker.loading": "正在读取本机可用模型…",
  "model_picker.empty": "暂未获取到可用模型列表",
  "model_picker.current_badge": "当前",
  "model_picker.next_badge": "下条生效",
  "chat.uploaded_count": "已上传 {count} 个附件",
  "chat.upload_failed": "附件上传失败",
  "chat.pasted_image": "检测到粘贴图片，正在上传…",
  "chat.compact_sent": "已向桌面端发送 /compact 压缩指令",
  "chat.compact_failed": "发送压缩指令失败",

  // Context popover
  "ctx.close_aria": "关闭上下文面板",
  "ctx.title": "上下文",
  "ctx.cache_pct": "缓存 {pct}%",
  "ctx.used": "已使用",
  "ctx.cache_read": "缓存读取",
  "ctx.last_input": "本次输入",
  "ctx.last_output": "本次输出",
  "ctx.cumulative": "累计消耗",
  "ctx.summary": "共 {turns} 轮对话 · {calls} 次调用",
  "ctx.compacting": "正在压缩…",
  "ctx.compact_confirm": "再点确认压缩 (/compact)",
  "ctx.compact": "压缩上下文",

  // Doc viewer sheet
  "doc.default_title": "文档预览",
  "doc.read_failed": "读取文档内容失败",
  "doc.copy_fail": "复制失败，请长按正文手动复制",
  "doc.truncated": " · 已截断前 1.5MB",
  "doc.switch_formatted_aria": "切换排版视图",
  "doc.switch_raw_aria": "查看 Markdown 源码",
  "doc.formatted": "排版",
  "doc.raw": "源码",
  "doc.copy_all": "复制全文",
  "doc.close_aria": "关闭文档预览",
  "doc.loading": "正在从 Mac 读取文档…",

  // Files sheet
  "files.title": "文件改动（{count}）",
  "files.close_aria": "关闭文件改动",
  "files.empty": "本会话暂未记录文件写入或编辑操作",
  "files.edit_count": "{count} 次修改",
  "files.edit_count_one": "1 次修改",
  "files.preview": "在线阅读",
  "files.preview_image": "预览图片",
  "files.preview_video": "播放视频",
  "files.preview_pdf": "预览 PDF",
  "files.preview_html": "预览网页",
  "files.preview_audio": "播放音频",
  "files.checking_git": "正在检查 Git 差异…",
  "files.git_diff": "Git 工作区差异",
  "files.git_truncated": "（已截断前 32KB）",
  "files.copy": "复制",
  "files.copied_diff": "已复制 Git 差异",

  // Sheet detents
  "sheet.to_half_aria": "切换至半屏视图",
  "sheet.to_full_aria": "展开至全屏视图",

  // Floating bubble / notifications
  "notif.bell_aria": "展开桌面未读通知",
  "notif.title": "未读通知（{count}）",
  "notif.clear_all": "全部已读",
  "notif.close_aria": "关闭通知面板",
  "notif.empty": "暂无未读桌面通知",

  // Approval modal
  "approval.title": "权限审批请求",
  "approval.seconds": "{sec}秒",
  "approval.request_headline": "“{project}”正在请求{type}",
  "approval.detail_prefix": "请求内容：",
  "approval.conv_prefix": "所属会话：",
  "approval.deny": "拒绝",
  "approval.allow": "允许执行",
  "approval.busy": "处理中…",
  "approval.type_shell": "终端命令执行权限",
  "approval.type_write": "本地文件写入权限",
  "approval.type_delete": "本地文件删除权限",
  "approval.type_browser": "浏览器自动化操作权限",
  "approval.type_sensitive": "敏感操作执行权限",
  "approval.default_project": "Antigravity 桌面端",

  // New chat sheet
  "newchat.title": "新建桌面端任务",
  "newchat.close_aria": "关闭新建任务",
  "newchat.project_label": "目标项目（与电脑桌面端同步）",
  "newchat.project_default": "默认不指定项目",
  "newchat.model_label": "模型选择",
  "newchat.model_default": "跟随桌面默认模型",
  "newchat.title_label": "任务标题（选填，留空自动生成）",
  "newchat.title_placeholder": "例如：检查第 3 章参考文献格式",
  "newchat.prompt_label": "指令内容",
  "newchat.prompt_placeholder": "输入指令（打 / 可联想电脑 Skill），或点下方相册/文件/技能…",
  "newchat.empty_toast": "请输入任务内容或添加截图/文件",
  "newchat.create_failed": "创建桌面会话失败",
  "newchat.upload_failed": "上传失败",
  "newchat.remove_att_aria": "移除附件",
  "newchat.submitting": "发起中…",
  "newchat.submit": "发给电脑",

  // Skill picker sheet
  "skills.title": "调用电脑 Skill（{count}）",
  "skills.refresh_aria": "刷新技能列表",
  "skills.close_aria": "关闭技能列表",
  "skills.search_placeholder": "搜索技能名或用途，如 laohu、游戏、视频…",
  "skills.tip_prefix": "点击技能即可插入 ",
  "skills.tip_mid": " 指令；也可直接在输入框打 ",
  "skills.tip_suffix": " 快速联想。",
  "skills.scanning": "正在扫描电脑技能目录…",
  "skills.empty": "没有匹配的技能",
  "skills.collapse": "收起",
  "skills.expand": "展开查看",
  "skills.scope_workspace": "当前项目专属",
  "skills.scope_user": "电脑个人技能",
  "skills.scope_plugin": "已启用插件技能",
  "skills.scope_builtin": "Antigravity 系统内置",
  "skills.badge_workspace": "当前项目",
  "skills.badge_user": "个人技能",
  "skills.badge_plugin": "插件",
  "skills.badge_builtin": "系统内置",

  // Image lightbox
  "lightbox.hint": "双指缩放 · 下滑关闭",
  "lightbox.swipe_hint": "左右滑切换 · 下滑关闭",
  "lightbox.prev_aria": "上一张图片",
  "lightbox.next_aria": "下一张图片",
  "lightbox.close_aria": "关闭大图预览",
  "lightbox.alt": "原图预览",

  // Markdown block
  "md.copy": "复制",
  "md.copied_badge": "✓ 已复制",
  "md.code_copied": "已复制代码块内容",
  "md.code_copy_fail": "复制失败，请长按代码手动复制",
  "md.doc_default": "文档",
  "md.doc_copy_aria": "复制 {label} 全文",
  "md.badge_image": "图片",
  "md.badge_video": "视频",
  "md.badge_pdf": "PDF",
  "md.badge_html": "网页",
  "md.badge_audio": "音频",
  "md.media_preview_aria": "预览 {label}",

  // Lazy rich-media preview sheet (PDF / Video / Audio / HTML)
  "media.loading": "正在准备预览…",
  "media.load_failed": "加载预览失败",
  "media.open_native": "系统打开",
  "media.open_fullscreen": "新窗口",
  "media.download": "下载",
  "media.close_aria": "关闭预览",
  "media.mode_preview": "预览",
  "media.mode_source": "源码",
  "media.html_sandbox_note": "沙箱隔离渲染，支持同目录样式与脚本，不共享本机凭证",
  "media.pdf_pages_meta": "共 {count} 页",
  "media.pdf_page_badge": "第 {page} / {total} 页",
  "media.pdf_tap_zoom": "点击页面可双指放大",
  "media.pdf_page_loading": "正在渲染第 {page} 页…",
  "media.pdf_page_retry": "页面渲染失败，点击重试",
  "media.pdf_fallback_title": "Mac 端未启用按页渲染",
  "media.pdf_fallback_desc": "可直接调用系统原生 PDF 阅读器浏览，支持全文搜索、复制文字与转发分享。",
  "media.pdf_open_native_btn": "在系统阅读器中打开 PDF",
  "media.video_unsupported_title": "当前浏览器无法直接解码此视频格式",
  "media.video_unsupported_desc": "请点击下方按钮在系统播放器打开或下载查看。",
  "media.video_smooth": "流畅",
  "media.video_original": "原画",
  "media.video_preparing_hls": "Mac 正在硬件加速切片，稍候即播…",
  "media.video_preparing_mp4": "Mac 正在硬件压制流畅流…",
  "media.video_buffering": "缓冲中…",
  "media.video_tap_play": "轻点播放",
  "media.video_retry": "重新加载",
  "media.video_hls_live_note": "Apple 硬件加速边转边播中（2 秒低码切片），几秒后即可自由拖至片尾",
  "media.video_hls_ready_note": "540p 低流量流畅缓存已就绪，5G 与弱网下可秒开与任意拖拽",
  "media.video_original_note": "当前为原画流（2 MB 分片直出），大视频在 5G 下可切换流畅秒播",
  "media.video_switch_smooth": "切换流畅边转边播",
  "media.video_switch_original": "切回原画",
  "media.other_title": "暂不支持在应用内直接预览该格式",
  "media.other_desc": "请点击下方按钮由系统打开或下载文件。",
  "media.ticket_failed": "生成临时打开链接失败",

  // Face ID lock screen
  "faceid.locked_title": "Antigravity 遥控台已锁定",
  "faceid.locked_sub": "请使用本机 Face ID 验证身份后继续控制 Mac 桌面端",
  "faceid.unlock_busy": "正在唤起 Face ID…",
  "faceid.unlock_btn": "使用 Face ID 解锁",
  "faceid.pin_fallback_btn": "改用 Mac 6 位 PIN 码临时解锁",
  "faceid.pin_placeholder": "输入 Mac 当前 6 位 PIN",
  "faceid.pin_submit": "确认 PIN 解锁",
  "faceid.back_to_faceid": "返回 Face ID 解锁",
  "faceid.locked_sub_android": "请使用本机指纹或面容验证身份后继续控制Mac桌面端",
  "faceid.unlock_busy_android": "正在唤起生物识别…",
  "faceid.unlock_btn_android": "使用生物识别解锁",
  "faceid.back_to_faceid_android": "返回生物识别解锁",
  "faceid.canceled": "生物识别验证已取消，点击下方按钮重试",
  "faceid.tap_to_prompt": "请点击按钮主动唤起身份验证",
  "faceid.failed": "身份验证失败，可重试或改用Mac 6位PIN解锁",
  "faceid.pin_invalid": "请输入 Mac 终端当前的 6 位数字配对 PIN 码",
  "faceid.pin_failed": "PIN 码验证失败",

  // Face ID / Biometric & Push helper messages
  "faceid.need_https": "生物识别锁仅在HTTPS域名下可用，局域网明文HTTP暂不支持",
  "faceid.no_webauthn": "当前浏览器不支持 WebAuthn 生物识别",
  "faceid.not_available": "当前设备未检测到可用的面容或指纹认证器",
  "faceid.check_failed": "无法检测本机生物识别可用性",
  "faceid.unsupported": "当前设备不支持生物识别锁",
  "faceid.bind_canceled": "已取消生物识别绑定",
  "faceid.enabled_ok": "已开启生物识别应用锁，切后台返回自动解锁",
  "faceid.disabled_ok": "已关闭生物识别应用锁",
  "faceid.setup_failed": "生物识别设置失败，请确认使用HTTPS访问",

  "push.need_https": "系统推送需在HTTPS域名下使用，局域网HTTP暂不支持",
  "push.need_homescreen": "请先在 Safari 点“分享 → 添加到主屏幕”后，从主屏幕图标打开再开启推送",
  "push.unsupported_browser": "当前浏览器暂不支持Web Push推送，建议使用Chrome或iOS 16.4+主屏幕App",
  "push.unsupported": "当前环境不支持系统推送",
  "push.perm_denied": "未获得系统通知权限，请在系统或浏览器通知设置中允许本应用通知",
  "push.no_vapid": "Mac 端未返回推送公钥",
  "push.incomplete_sub": "浏览器推送订阅信息不完整，请重试",
  "push.enabled_ok": "已开启系统推送，锁屏也能收到任务完成通知",
  "push.disabled_ok": "已关闭系统推送通知",
  "push.disable_failed": "关闭推送失败，请稍后重试",
  "push.setup_failed": "系统推送设置失败",
  "push.test_ok": "已发出测试推送，请留意手机顶部通知",
  "push.test_fail": "测试推送未送达：{reason}",
  "push.test_fail_default": "请确认已允许系统通知",
  "push.test_err": "发送测试推送失败",

  // App-level toasts & API errors
  "app.reloading": "正在拉取最新版本并刷新…",
  "app.auth_expired": "设备凭证已失效，请重新配对",
  "app.reconnected": "网络已恢复连接",
  "app.created_task": "已在电脑桌面端创建任务",
  "app.archived_conv": "已归档隐藏该会话",
  "app.pinned_conv": "已置顶到首页最上方",
  "app.unpinned_conv": "已取消置顶",
  "app.starred_conv": "已标为星标会话",
  "app.unstarred_conv": "已取消星标",
  "app.renamed_conv": "已保存新标题（桌面端已同步）",
  "app.update_conv_failed": "更新会话状态失败",
  "app.approval_allowed": "已允许执行",
  "app.approval_denied": "已拒绝执行",
  "app.view_error_title": "当前页面渲染异常",
  "app.view_error_desc": "已隔离局部错误，不会影响其他功能，请重试恢复。",
  "app.view_error_back": "返回列表",
  "app.approval_failed": "审批操作失败",
  "app.paired_ok": "设备配对成功",
  "app.synced_list": "已同步最新会话列表",
  "app.marked_all_read": "已全部标为已读",
  "api.network_switching": "网络切换中，连接暂时中断，请稍候再试",
  "api.request_failed": "请求失败 ({status})",
  "api.pair_failed": "配对失败",

  // Time ago
  "time.just_now": "刚刚",
  "time.mins_ago": "{n} 分钟前",
  "time.hours_ago": "{n} 小时前",
  "time.days_ago": "{n} 天前",

  // Multi-Engine / Codex Workbench
  "engine.antigravity": "Antigravity",
  "engine.codex": "Codex",
  "engine.switch_aria": "切换工作台引擎",
  "engine.codex_ready": "Codex 已就绪",
  "engine.codex_offline": "Codex 未连接",
  "engine.codex_cli_label": "Codex 引擎：",
  "newchat.title_codex": "新建 Codex 对话",
  "codex.effort_label": "推理深度",
  "codex.effort_default": "默认档位",
  "codex.approval_label": "审批策略",
  "codex.approval_default": "跟随本机配置",
  "codex.approval_on_request": "按需审批",
  "codex.approval_untrusted": "严格审批",
  "codex.approval_never": "全自动放行",
  "codex.policy_updated_toast": "Codex 策略已更新",
  "question.title": "需要您做选择",
  "question.recommended": "推荐",
  "question.multi_hint": "可多选",
  "question.other_option": "自定义补充...",
  "question.other_placeholder": "输入您的自定义选择或补充说明...",
  "question.defer_desktop": "转交电脑端",
  "question.cancel": "跳过",
  "question.submit": "确认提交",
  "question.submitting": "提交中...",
  "question.submitted_toast": "已提交您的选择",
  "question.deferred_toast": "已转交电脑端处理",
  "question.submit_failed": "提交选择失败",
  "sel.comment_btn": "评论选中",
  "sel.quote_btn": "引用",
  "sel.clear_aria": "取消选中",
  "sel.remove_comment_aria": "删除这条批注",
  "sel.modal_title": "评论选中内容",
  "sel.modal_edit_title": "编辑批注",
  "sel.modal_placeholder": "输入对这段内容的修改建议、疑问或批注...",
  "sel.modal_cancel": "取消",
  "sel.modal_add": "加入对话框",
  "sel.modal_update": "保存修改",
  "sel.added_toast": "已加入对话框，可继续划选或直接发送",
  "sel.updated_toast": "已更新批注",
} as const;

export type MessageKey = keyof typeof ZH_MESSAGES;

const EN_MESSAGES: Record<MessageKey, string> = {
  // Meta & Brand
  "app.title": "AGY Remote · Antigravity",
  "app.brand_home": "AGY Hub",
  "app.brand_pair": "Antigravity Remote",
  "app.brand_pair_sub": "Private Encrypted Pairing",

  // Connection
  "conn.lan": "LAN",
  "conn.remote": "Live",
  "conn.reconnecting": "Syncing",
  "conn.mac_default": "Mac Desktop",
  "conn.desktop_connected": "Desktop Connected",
  "conn.local_log_only": "Local Log Mode",
  "conn.bonjour_label": "LAN Bonjour: ",
  "conn.lan_label": "Current Wi-Fi: ",

  // Language switcher
  "lang.title": "Language",
  "lang.subtitle": "Auto-detect system language or switch anytime",
  "lang.auto": "Auto",
  "lang.zh": "中文",
  "lang.en": "EN",
  "lang.switch_aria": "Switch to Chinese",
  "lang.switched_toast": "Switched to English",

  // Home header & controls
  "home.refresh_aria": "Refresh desktop chats",
  "home.new": "New",
  "home.search_placeholder": "Search chats…",
  "home.search_clear_aria": "Clear search",
  "home.view_tablist_aria": "List view mode",
  "home.view_projects": "Projects",
  "home.view_recent": "Recent",
  "home.install_title": "Install App",
  "home.install_sub": "Full-screen standalone launch & system Back support",
  "home.install_btn": "Install",
  "home.installed_ok": "Added to Home Screen",
  "home.update_banner": "New version available — tap to update instantly",
  "home.update_reload": "Update & Reload",
  "home.unpair": "Unpair",

  // Home settings (Push & Biometric Lock)
  "settings.push_title": "Lock-Screen Push Alerts",
  "settings.push_sub": "Task & approval banners on iPhone (HTTPS Home Screen)",
  "settings.push_sub_android": "Task & approval alerts (requires HTTPS & FCM)",
  "settings.push_test": "Test",
  "settings.faceid_title": "Face ID App Lock",
  "settings.faceid_title_android": "Biometric App Lock",
  "settings.faceid_sub": "Instant biometric unlock on reopen or return (HTTPS)",
  "settings.faceid_sub_android": "Fingerprint or face unlock on reopen or return (HTTPS)",
  "settings.status_busy": "Working…",
  "settings.status_verifying": "Verifying…",
  "settings.status_on": "Enabled",
  "settings.status_enable": "Enable",

  // Pull to refresh
  "pull.syncing": "Syncing latest chats…",
  "pull.release": "Release to refresh",
  "pull.down": "Pull to refresh",

  // Home sections & rows
  "home.pinned_title": "Pinned & Starred ({count})",
  "home.swipe_hint": "Swipe left for actions",
  "home.state_running": "Running",
  "home.state_error_unread": "Error · unread",
  "home.state_done_unread": "Completed · unread",
  "home.group_running": "Running chat in project",
  "home.group_error_unread": "Unread error in project",
  "home.group_done_unread": "Unread completion in project",
  "home.manage_conv_aria": "Manage chat {title}",
  "home.new_in_project_aria": "New chat in {project}",
  "home.expand_project_aria": "Expand project chats",
  "home.collapse_project_aria": "Collapse project chats",
  "home.loading_projects_aria": "Loading projects",
  "home.loading_convs_aria": "Loading chats",
  "home.empty_projects_search": "No matching projects or chats",
  "home.empty_projects_syncing": "Syncing desktop projects…",
  "home.empty_projects_search_hint": "Try a different keyword",
  "home.empty_projects_new_hint": "Or tap \"New\" at the top right to send a task to Mac",
  "home.clear_search": "Clear search",
  "home.empty_convs_search": "No matching chats",
  "home.empty_convs_syncing": "Syncing desktop chats…",
  "home.loading_all_convs": "Loading all chats…",
  "home.collapse_to_3": "Show latest 3",
  "home.expand_more": "Show more ({count} more)",
  "home.other_chats": "Other Chats",
  "home.desktop_chat": "Desktop Chat",

  // Home action sheet
  "action.close_aria": "Close chat actions",
  "action.rename_placeholder": "Enter a new chat title…",
  "action.cancel": "Cancel",
  "action.save_title": "Save Title",
  "action.unpin": "Unpin",
  "action.pin_top": "Pin to Top",
  "action.unstar": "Remove Star",
  "action.star": "Star Chat",
  "action.rename": "Rename Chat",
  "action.archive_confirm": "Tap again to archive (restorable on desktop)",
  "action.archive": "Archive Chat",

  // Swipeable row
  "swipe.release_archive": "Release to Archive",
  "swipe.unpin": "Unpin",
  "swipe.pin": "Pin",
  "swipe.archive": "Archive",

  // Pairing view
  "pair.default_device": "My iPhone",
  "pair.qr_expired": "QR code expired. Enter the 6-digit PIN instead.",
  "pair.pin_invalid": "Enter the 6-digit PIN shown in your Mac terminal",
  "pair.failed": "Pairing failed. Check whether the PIN has expired.",
  "pair.pin_label": "6-Digit Pairing PIN (shown in Mac terminal)",
  "pair.pin_placeholder": "e.g. 931906",
  "pair.device_label": "Device Name",
  "pair.submitting": "Pairing securely…",
  "pair.submit": "Pair & Open Console",
  "pair.footer": "Connects directly to your Mac's Antigravity Desktop. In Safari, tap \"Share → Add to Home Screen\" for the native app experience.",
  "pair.footer_android": "Connects directly to your Mac's Antigravity Desktop. Tap the browser menu → \"Install app\" or \"Add to Home Screen\" for full-screen native use.",

  // Chat view
  "chat.back": "Chats",
  "chat.refresh_aria": "Refresh conversation",
  "chat.synced_toast": "Conversation synced",
  "chat.reconnecting_desc": "Reconnecting seamlessly (Wi-Fi / 5G handoff)…",
  "chat.connected_desc": "Seamless Wi-Fi & 5G handoff · No restart needed",
  "chat.update_reload_app": "Update & Reload",
  "chat.pinned": "Pinned",
  "chat.pin": "Pin",
  "chat.starred": "Starred",
  "chat.star": "Star",
  "chat.rename": "Rename",
  "chat.save": "Save",
  "chat.update_banner": "New version available — tap to update",
  "chat.loading_older": "Loading earlier messages…",
  "chat.load_older": "Load earlier messages",
  "chat.load_older_count": " (~{count} more)",
  "chat.load_older_failed": "Failed to load earlier history. Please retry.",
  "chat.loading_content_aria": "Loading conversation",
  "chat.empty": "No messages yet. Type below to control Mac desktop.",
  "chat.empty_cta": "Start typing",
  "chat.steps_ran": "Ran {count} steps",
  "chat.steps_ran_one": "Ran 1 step",
  "chat.steps_and_notes": "{notes} updates · {steps} steps",
  "chat.notes_only": "{notes} intermediate updates",
  "chat.notes_only_one": "1 intermediate update",
  "chat.notes_heading": "Progress updates · {count}",
  "chat.show_all_steps": "Show all {count} details",
  "chat.hide_all_steps": "Show fewer",
  "chat.show_all_notes": "Show all {count} updates",
  "chat.hide_all_notes": "Collapse updates",
  "chat.expand_note": "Expand",
  "chat.collapse_note": "Collapse",
  "chat.noise_folded": "{count} status & wait ops hidden",
  "chat.thinking_parts_count": "{count} parts",
  "chat.show_earlier_thinking": "Show {count} earlier parts",
  "chat.hide_earlier_thinking": "Latest only",
  "chat.view_thinking": "View reasoning",
  "chat.copied": "Copied",
  "chat.copy_reply": "Copy",
  "chat.copy_reply_ok": "Copied to clipboard",
  "chat.copy_reply_fail": "Copy failed — press and hold text to copy",
  "chat.quote_reply": "Quote",
  "chat.quote_reply_ok": "Quoted into composer",
  "chat.stop_btn": "Stop",
  "chat.stop_aria": "Stop current generation",
  "chat.stopping": "Stopping…",
  "chat.stop_sent": "Stop requested — tool calls are being halted",
  "chat.stop_failed": "Failed to stop generation",
  "chat.reedit_btn": "Re-edit",
  "chat.stop_and_reedit": "Stop & edit",
  "chat.recall_reedit": "Recall & edit",
  "chat.reedit_loaded": "Loaded into composer for editing",
  "chat.reedit_loaded_att": "Loaded text & {count} attachment(s) (zero re-upload)",
  "chat.reedit_partial_att": "Loaded text & {loaded}/{total} attachment(s)",
  "chat.reedit_restoring": "Restoring original attachments…",
  "chat.search_placeholder": "Search this chat…",
  "chat.search_clear_aria": "Clear chat search",
  "chat.search_prev_aria": "Previous match",
  "chat.search_next_aria": "Next match",
  "chat.search_no_match": "No match",
  "chat.quick_phrases_title": "Quick Prompts",
  "chat.quick_phrases_manage": "Edit",
  "chat.quick_phrases_done": "Done",
  "chat.quick_phrases_add_placeholder": "Add quick prompt…",
  "chat.quick_phrases_add_btn": "Add",
  "chat.quick_phrases_reset": "Reset",
  "chat.quick_phrases_limit": "Up to {max} quick prompts",
  "chat.quick_phrases_remove_aria": "Remove prompt {text}",
  "chat.copy_doc_ok": "Copied full content of {label}",
  "chat.copy_doc_fail": "Copy failed — tap filename to open and copy manually",
  "chat.read_doc_fail": "Failed to read document",
  "chat.video_badge": "Video",
  "chat.sending_to_mac": "Sending to Mac…",
  "chat.delivered_to_mac": "✓ Delivered to Mac, waiting for reply",
  "chat.send_failed": "Failed to send",
  "chat.send_failed_detail": "Send failed — check Mac desktop status",
  "chat.retry": "Retry",
  "chat.remove": "Remove",
  "chat.mac_thinking": "Mac desktop is thinking & working…",
  "chat.step_n": "Step {count}",
  "chat.running": "Running",
  "chat.subagents_running": "{count} subagent running",
  "chat.subagents_running_many": "{count} subagents running",
  "chat.subagent_background": "Running in background…",
  "chat.waiting_subagents": "Waiting for background subagents…",
  "chat.modified_files": "{count} modified files",
  "chat.modified_files_one": "1 modified file",
  "chat.scroll_bottom_aria": "Jump to latest message",
  "chat.latest_messages": "Latest",
  "chat.remove_att_aria": "Remove attachment",
  "chat.skills_loading": "Loading desktop skills…",
  "chat.skills_count_hint": "Desktop Skills ({count} · scroll to pick)",
  "chat.skills_browse": "Browse all",
  "chat.composer_placeholder": "Message Mac desktop…",
  "chat.composer_queued_placeholder": "Turn running — message will queue…",
  "chat.more_actions_aria": "Open attachments and skills menu",
  "chat.model_picker_aria": "Switch conversation model",
  "chat.model_default": "Default Model",
  "chat.model_switched_toast": "Next message will use {model}",
  "chat.send_aria": "Send to desktop",
  "chat.photo_aria": "Choose photo or video from library",
  "chat.uploading": "Uploading…",
  "chat.photo": "Photos",
  "chat.photo_menu_sub": "Images & videos",
  "chat.file_aria": "Choose local file",
  "chat.file": "Files",
  "chat.file_menu_sub": "PDFs, docs & code",
  "chat.skill_aria": "Invoke desktop Skill",
  "chat.skill": "Skills",
  "chat.skill_menu_sub": "Desktop / slash skills",
  "chat.context_short": "Ctx",

  // In-chat model picker sheet
  "model_picker.title": "Switch Model",
  "model_picker.subtitle": "Applied automatically on your next message",
  "model_picker.close_aria": "Close model picker",
  "model_picker.loading": "Loading available models…",
  "model_picker.empty": "No available models found",
  "model_picker.current_badge": "Active",
  "model_picker.next_badge": "Next",
  "chat.uploaded_count": "Uploaded {count} attachment(s)",
  "chat.upload_failed": "Attachment upload failed",
  "chat.pasted_image": "Pasted image detected, uploading…",
  "chat.compact_sent": "Sent /compact command to Mac desktop",
  "chat.compact_failed": "Failed to send /compact command",

  // Context popover
  "ctx.close_aria": "Close context panel",
  "ctx.title": "Context",
  "ctx.cache_pct": "Cache {pct}%",
  "ctx.used": "Used",
  "ctx.cache_read": "Cache Read",
  "ctx.last_input": "Last Input",
  "ctx.last_output": "Last Output",
  "ctx.cumulative": "Total Used",
  "ctx.summary": "{turns} turns · {calls} calls",
  "ctx.compacting": "Compacting…",
  "ctx.compact_confirm": "Tap again to compact (/compact)",
  "ctx.compact": "Compact Context",

  // Doc viewer sheet
  "doc.default_title": "Document",
  "doc.read_failed": "Failed to load document content",
  "doc.copy_fail": "Copy failed — press and hold to copy manually",
  "doc.truncated": " · Truncated to 1.5 MB",
  "doc.switch_formatted_aria": "Switch to formatted view",
  "doc.switch_raw_aria": "View raw Markdown source",
  "doc.formatted": "Preview",
  "doc.raw": "Source",
  "doc.copy_all": "Copy All",
  "doc.close_aria": "Close document viewer",
  "doc.loading": "Loading document from Mac…",

  // Files sheet
  "files.title": "Modified Files ({count})",
  "files.close_aria": "Close modified files",
  "files.empty": "No file writes or edits recorded in this chat",
  "files.edit_count": "{count} edits",
  "files.edit_count_one": "1 edit",
  "files.preview": "Preview",
  "files.preview_image": "View Image",
  "files.preview_video": "Play Video",
  "files.preview_pdf": "View PDF",
  "files.preview_html": "Live HTML",
  "files.preview_audio": "Play Audio",
  "files.checking_git": "Checking Git diff…",
  "files.git_diff": "Git Working Diff",
  "files.git_truncated": " (truncated to 32 KB)",
  "files.copy": "Copy",
  "files.copied_diff": "Git diff copied",

  // Sheet detents
  "sheet.to_half_aria": "Switch to half-height sheet",
  "sheet.to_full_aria": "Expand to full-screen sheet",

  // Floating bubble / notifications
  "notif.bell_aria": "Open unread desktop alerts",
  "notif.title": "Unread Alerts ({count})",
  "notif.clear_all": "Mark all read",
  "notif.close_aria": "Close alerts panel",
  "notif.empty": "No unread desktop alerts",

  // Approval modal
  "approval.title": "Permission Request",
  "approval.seconds": "{sec}s",
  "approval.request_headline": "\"{project}\" is requesting {type}",
  "approval.detail_prefix": "Action: ",
  "approval.conv_prefix": "Chat: ",
  "approval.deny": "Deny",
  "approval.allow": "Allow",
  "approval.busy": "Working…",
  "approval.type_shell": "terminal command permission",
  "approval.type_write": "local file write permission",
  "approval.type_delete": "local file delete permission",
  "approval.type_browser": "browser automation permission",
  "approval.type_sensitive": "sensitive operation permission",
  "approval.default_project": "Antigravity Desktop",

  // New chat sheet
  "newchat.title": "New Desktop Task",
  "newchat.close_aria": "Close new task sheet",
  "newchat.project_label": "Target Project (synced with Mac)",
  "newchat.project_default": "No specific project",
  "newchat.model_label": "Model",
  "newchat.model_default": "Desktop default model",
  "newchat.title_label": "Task Title (optional, auto-generated)",
  "newchat.title_placeholder": "e.g., Check Chapter 3 references",
  "newchat.prompt_label": "Prompt",
  "newchat.prompt_placeholder": "Enter instructions (type / for desktop Skills), or attach photos/files below…",
  "newchat.empty_toast": "Enter a prompt or attach a photo/file",
  "newchat.create_failed": "Failed to create desktop chat",
  "newchat.upload_failed": "Upload failed",
  "newchat.remove_att_aria": "Remove attachment",
  "newchat.submitting": "Starting…",
  "newchat.submit": "Send to Mac",

  // Skill picker sheet
  "skills.title": "Desktop Skills ({count})",
  "skills.refresh_aria": "Refresh skills list",
  "skills.close_aria": "Close skills picker",
  "skills.search_placeholder": "Search skills by name or purpose…",
  "skills.tip_prefix": "Tap any skill to insert ",
  "skills.tip_mid": ", or type ",
  "skills.tip_suffix": " directly in the composer.",
  "skills.scanning": "Scanning desktop skills…",
  "skills.empty": "No matching skills",
  "skills.collapse": "Hide",
  "skills.expand": "Show",
  "skills.scope_workspace": "Workspace Skills",
  "skills.scope_user": "Personal Skills",
  "skills.scope_plugin": "Enabled Plugin Skills",
  "skills.scope_builtin": "Antigravity Built-in",
  "skills.badge_workspace": "Workspace",
  "skills.badge_user": "Personal",
  "skills.badge_plugin": "Plugin",
  "skills.badge_builtin": "Built-in",

  // Image lightbox
  "lightbox.hint": "Pinch to zoom · Swipe down",
  "lightbox.swipe_hint": "Swipe to browse · Drag down",
  "lightbox.prev_aria": "Previous image",
  "lightbox.next_aria": "Next image",
  "lightbox.close_aria": "Close image preview",
  "lightbox.alt": "Full image preview",

  // Markdown block
  "md.copy": "Copy",
  "md.copied_badge": "✓ Copied",
  "md.code_copied": "Code block copied",
  "md.code_copy_fail": "Copy failed — press and hold code to copy",
  "md.doc_default": "Document",
  "md.doc_copy_aria": "Copy full content of {label}",
  "md.badge_image": "IMG",
  "md.badge_video": "VIDEO",
  "md.badge_pdf": "PDF",
  "md.badge_html": "HTML",
  "md.badge_audio": "AUDIO",
  "md.media_preview_aria": "Preview {label}",

  // Lazy rich-media preview sheet (PDF / Video / Audio / HTML)
  "media.loading": "Preparing preview…",
  "media.load_failed": "Failed to load preview",
  "media.open_native": "Open",
  "media.open_fullscreen": "Open Tab",
  "media.download": "Download",
  "media.close_aria": "Close preview",
  "media.mode_preview": "Preview",
  "media.mode_source": "Source",
  "media.html_sandbox_note": "Sandboxed preview with local assets; device credentials stay isolated",
  "media.pdf_pages_meta": "{count} pages",
  "media.pdf_page_badge": "Page {page} / {total}",
  "media.pdf_tap_zoom": "Tap page to pinch-zoom",
  "media.pdf_page_loading": "Rendering page {page}…",
  "media.pdf_page_retry": "Render failed — tap to retry",
  "media.pdf_fallback_title": "Mac page renderer unavailable",
  "media.pdf_fallback_desc": "Open directly in your native PDF viewer for search, text copy, and sharing.",
  "media.pdf_open_native_btn": "Open in Native PDF Viewer",
  "media.video_unsupported_title": "Browser cannot decode this video format directly",
  "media.video_unsupported_desc": "Open in your native player or download the file instead.",
  "media.video_smooth": "Smooth",
  "media.video_original": "Original",
  "media.video_preparing_hls": "Mac is hardware-slicing for instant playback…",
  "media.video_preparing_mp4": "Mac is preparing smooth stream…",
  "media.video_buffering": "Buffering…",
  "media.video_tap_play": "Tap to play",
  "media.video_retry": "Retry",
  "media.video_hls_live_note": "Hardware live-slicing (2s low-bitrate segments); full seek unlocks in seconds",
  "media.video_hls_ready_note": "540p low-data smooth cache ready for instant 5G scrubbing",
  "media.video_original_note": "Original stream (2 MB chunks); switch to Smooth for faster 5G playback",
  "media.video_switch_smooth": "Switch to Smooth Stream",
  "media.video_switch_original": "Switch to Original",
  "media.other_title": "In-app preview is not available for this format",
  "media.other_desc": "Use the button below to open in a native app or download.",
  "media.ticket_failed": "Failed to generate temporary link",

  // Face ID lock screen
  "faceid.locked_title": "Antigravity Remote Locked",
  "faceid.locked_sub": "Verify with Face ID to continue controlling your Mac desktop",
  "faceid.unlock_busy": "Opening Face ID…",
  "faceid.unlock_btn": "Unlock with Face ID",
  "faceid.pin_fallback_btn": "Use Mac 6-Digit PIN Instead",
  "faceid.pin_placeholder": "Enter current Mac 6-digit PIN",
  "faceid.pin_submit": "Unlock with PIN",
  "faceid.back_to_faceid": "Back to Face ID",
  "faceid.locked_sub_android": "Verify with fingerprint or face unlock to continue controlling your Mac desktop",
  "faceid.unlock_busy_android": "Opening biometric prompt…",
  "faceid.unlock_btn_android": "Unlock with Biometrics",
  "faceid.back_to_faceid_android": "Back to Biometric Unlock",
  "faceid.canceled": "Biometric check canceled — tap below to try again",
  "faceid.tap_to_prompt": "Tap the button below to trigger biometric unlock",
  "faceid.failed": "Biometric unlock failed — retry or use your Mac 6-digit PIN",
  "faceid.pin_invalid": "Enter the current 6-digit pairing PIN from your Mac terminal",
  "faceid.pin_failed": "PIN verification failed",

  // Face ID / Biometric & Push helper messages
  "faceid.need_https": "Biometric lock requires HTTPS (not supported over plain HTTP LAN)",
  "faceid.no_webauthn": "This browser does not support WebAuthn biometrics",
  "faceid.not_available": "No biometric authenticator detected on this device",
  "faceid.check_failed": "Unable to check biometric availability",
  "faceid.unsupported": "Biometric lock is not supported on this device",
  "faceid.bind_canceled": "Biometric lock setup canceled",
  "faceid.enabled_ok": "Biometric App Lock enabled — instant unlock on return",
  "faceid.disabled_ok": "Biometric App Lock disabled",
  "faceid.setup_failed": "Biometric setup failed — make sure you are using HTTPS",

  "push.need_https": "System push alerts require HTTPS (not supported over HTTP LAN)",
  "push.need_homescreen": "In Safari, tap \"Share → Add to Home Screen\" first, then open from the Home Screen icon",
  "push.unsupported_browser": "Web Push is not supported in this browser (use Chrome or iOS 16.4+ Home Screen App)",
  "push.unsupported": "Push notifications are not supported here",
  "push.perm_denied": "Notification permission not granted — allow alerts in device or browser notification settings",
  "push.no_vapid": "Mac gateway did not return a VAPID public key",
  "push.incomplete_sub": "Incomplete push subscription data — please retry",
  "push.enabled_ok": "Push alerts enabled — receive task alerts even when locked",
  "push.disabled_ok": "Push alerts disabled",
  "push.disable_failed": "Failed to disable push alerts — please retry",
  "push.setup_failed": "Push notification setup failed",
  "push.test_ok": "Test push sent — watch for the notification banner on your phone",
  "push.test_fail": "Test push not delivered: {reason}",
  "push.test_fail_default": "Make sure notifications are allowed",
  "push.test_err": "Failed to send test push",

  // App-level toasts & API errors
  "app.reloading": "Fetching latest version and reloading…",
  "app.auth_expired": "Device session expired — please pair again",
  "app.reconnected": "Network connection restored",
  "app.created_task": "Task created on Mac desktop",
  "app.archived_conv": "Conversation archived",
  "app.pinned_conv": "Pinned to top of Home",
  "app.unpinned_conv": "Unpinned",
  "app.starred_conv": "Marked as starred",
  "app.unstarred_conv": "Removed star",
  "app.renamed_conv": "Title saved & synced to Mac",
  "app.update_conv_failed": "Failed to update conversation",
  "app.approval_allowed": "Command allowed",
  "app.approval_denied": "Command denied",
  "app.view_error_title": "Something went wrong",
  "app.view_error_desc": "This view encountered an error and was isolated. Tap retry to recover.",
  "app.view_error_back": "Back to list",
  "app.approval_failed": "Approval action failed",
  "app.paired_ok": "Device paired successfully",
  "app.synced_list": "Synced latest conversations",
  "app.marked_all_read": "Marked all alerts as read",
  "api.network_switching": "Network switching — connection briefly interrupted, please retry",
  "api.request_failed": "Request failed ({status})",
  "api.pair_failed": "Pairing failed",

  // Time ago
  "time.just_now": "Just now",
  "time.mins_ago": "{n}m ago",
  "time.hours_ago": "{n}h ago",
  "time.days_ago": "{n}d ago",

  // Multi-Engine / Codex Workbench
  "engine.antigravity": "Antigravity",
  "engine.codex": "Codex",
  "engine.switch_aria": "Switch workbench engine",
  "engine.codex_ready": "Codex Ready",
  "engine.codex_offline": "Codex Offline",
  "engine.codex_cli_label": "Codex Engine: ",
  "newchat.title_codex": "New Codex Task",
  "codex.effort_label": "Reasoning Effort",
  "codex.effort_default": "Default effort",
  "codex.approval_label": "Approval Policy",
  "codex.approval_default": "Follow Mac config",
  "codex.approval_on_request": "On Request",
  "codex.approval_untrusted": "Strict (Untrusted)",
  "codex.approval_never": "Auto (Never ask)",
  "codex.policy_updated_toast": "Codex policy updated",
  "question.title": "Decision Needed",
  "question.recommended": "Recommended",
  "question.multi_hint": "Multi-select",
  "question.other_option": "Other / Custom...",
  "question.other_placeholder": "Type your custom decision or note...",
  "question.defer_desktop": "Answer on Mac",
  "question.cancel": "Dismiss",
  "question.submit": "Submit",
  "question.submitting": "Submitting...",
  "question.submitted_toast": "Selection submitted",
  "question.deferred_toast": "Handed off to Mac",
  "question.submit_failed": "Failed to submit selection",
  "sel.comment_btn": "Comment",
  "sel.quote_btn": "Quote",
  "sel.clear_aria": "Clear selection",
  "sel.remove_comment_aria": "Remove comment",
  "sel.modal_title": "Comment on Selection",
  "sel.modal_edit_title": "Edit Comment",
  "sel.modal_placeholder": "Write your feedback, edit request, or question...",
  "sel.modal_cancel": "Cancel",
  "sel.modal_add": "Add to Chat",
  "sel.modal_update": "Save",
  "sel.added_toast": "Added to composer — add more or send",
  "sel.updated_toast": "Comment updated",
};

const DICTIONARIES: Record<Lang, Record<MessageKey, string>> = {
  zh: ZH_MESSAGES,
  en: EN_MESSAGES,
};

export function translate(
  key: MessageKey,
  vars?: Record<string, string | number>,
  lang: Lang = getActiveLang()
): string {
  const dict = DICTIONARIES[lang] || ZH_MESSAGES;
  let template = dict[key] ?? ZH_MESSAGES[key] ?? key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      template = template.replace(new RegExp(`\\{${k}\\}`, "g"), String(v));
    }
  }
  return template;
}

const RISK_REASON_EN_MAP: Record<string, string> = {
  "强制删除本地文件或目录": "Force-delete local files or folders",
  "使用管理员（sudo）权限执行系统命令": "Run system command with administrator (sudo) privileges",
  "推送本地代码到 Git 远程仓库": "Push local commits to remote Git repository",
  "强制重置代码仓库（将清空未提交修改）": "Hard-reset Git repository (discards uncommitted changes)",
  "执行系统或磁盘级高危操作": "Execute high-risk system or disk operation",
  "递归开放目录全部读写执行权限": "Recursively grant full rwx permissions (chmod -R 777)",
};

export function localizeRiskReason(reason: string | undefined | null, lang: Lang): string {
  const raw = (reason || "").trim();
  if (!raw || lang === "zh") return raw;
  return RISK_REASON_EN_MAP[raw] || raw;
}

export function localizeSkillScopeBadge(
  scope: "workspace" | "user" | "plugin" | "builtin" | string,
  fallbackLabel: string,
  lang: Lang
): string {
  if (scope === "workspace") return translate("skills.badge_workspace", undefined, lang);
  if (scope === "user") return translate("skills.badge_user", undefined, lang);
  if (scope === "plugin") return translate("skills.badge_plugin", undefined, lang);
  if (scope === "builtin") return translate("skills.badge_builtin", undefined, lang);
  return fallbackLabel;
}

export function localizeProjectName(
  name: string | undefined | null,
  projectId: string | undefined | null,
  lang: Lang
): string {
  const trimmed = (name || "").trim();
  if (!projectId && (!trimmed || trimmed === "其他会话" || trimmed === "未分组会话")) {
    return translate("home.other_chats", undefined, lang);
  }
  return trimmed || translate("home.desktop_chat", undefined, lang);
}

const LIVE_LABEL_EN_MAP: Record<string, string> = {
  "正在思考与规划…": "Thinking & planning…",
  "正在思考…": "Thinking…",
  "正在执行…": "Running…",
  "正在生成回复…": "Generating reply…",
  "运行中": "Running",
  "Mac 桌面端正在思考与执行中…": "Mac desktop is thinking & working…",
};

export function localizeLiveLabel(label: string | undefined | null, lang: Lang): string {
  const raw = (label || "").trim();
  if (!raw) return translate("chat.mac_thinking", undefined, lang);
  if (lang === "zh") return raw;
  return LIVE_LABEL_EN_MAP[raw] || raw;
}

interface I18nContextValue {
  lang: Lang;
  pref: LangPref;
  setPref: (next: LangPref) => void;
  toggleLang: () => Lang;
  t: (key: MessageKey, vars?: Record<string, string | number>) => string;
}

const I18nContext = createContext<I18nContextValue | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [pref, setPrefState] = useState<LangPref>(() => getStoredLangPref());
  const [browserLang, setBrowserLang] = useState<Lang>(() => detectBrowserLang());

  useEffect(() => {
    const onLanguageChange = () => setBrowserLang(detectBrowserLang());
    window.addEventListener("languagechange", onLanguageChange);
    return () => window.removeEventListener("languagechange", onLanguageChange);
  }, []);

  const lang: Lang = pref === "auto" ? browserLang : pref;

  useEffect(() => {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    document.title = translate("app.title", undefined, lang);
  }, [lang]);

  const setPref = useCallback((next: LangPref) => {
    setPrefState(next);
    try {
      localStorage.setItem(LANG_PREF_KEY, next);
    } catch {
      // ignore
    }
  }, []);

  const toggleLang = useCallback((): Lang => {
    const next: Lang = lang === "zh" ? "en" : "zh";
    setPref(next);
    return next;
  }, [lang, setPref]);

  const t = useCallback(
    (key: MessageKey, vars?: Record<string, string | number>) => translate(key, vars, lang),
    [lang]
  );

  const value = useMemo<I18nContextValue>(
    () => ({ lang, pref, setPref, toggleLang, t }),
    [lang, pref, setPref, toggleLang, t]
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (!ctx) {
    const fallbackLang = getActiveLang();
    return {
      lang: fallbackLang,
      pref: getStoredLangPref(),
      setPref: () => {},
      toggleLang: () => fallbackLang,
      t: (key, vars) => translate(key, vars, fallbackLang),
    };
  }
  return ctx;
}
