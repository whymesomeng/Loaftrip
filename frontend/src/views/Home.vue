<script setup lang="ts">
import axios from "axios";
import { computed, reactive, ref } from "vue";
import { message } from "ant-design-vue";

import {
  cancelAgentSession,
  confirmAgentTool,
  generateTripStream,
  steerAgentSession,
  TripStreamError,
} from "../services/api";
import type {
  AgentEvent,
  Itinerary,
  TripRequestPayload,
} from "../types";

const emit = defineEmits<{
  generated: [itinerary: Itinerary];
}>();

const preferenceOptions = [
  "自然风景",
  "拍照",
  "美食",
  "古镇",
  "休闲",
];

const dietaryOptions = [
  "少辣",
  "不吃香菜",
  "不吃葱",
];

function formatDate(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

const today = new Date();
const todayPlus2 = new Date(today);
todayPlus2.setDate(todayPlus2.getDate() + 2);

const formState = reactive({
  destination: "大理",
  startDate: formatDate(today),
  endDate: formatDate(todayPlus2),
  travelers: 2,
  budget: 3200,
  hotelLevel: "舒适型",
  pace: "轻松",
  intercityMode: "高铁",
  localTransport: "公共交通优先",
  preferences: ["自然风景", "拍照", "美食"],
  dietaryPreferences: ["少辣"],
  notes:
    "需要一天两个景点（上午到下午、下午到晚上）；若要看海/日出请写明第几天（如「第三天看海」或「后面几天看日出」），不写则按普通景点推荐；要当地特色菜，避开网红店和网红景点。",
});

const isSubmitting = ref(false);
const liveEvents = ref<AgentEvent[]>([]);
const currentSessionId = ref<string | null>(null);
const streamStatus = ref<string>("");
const steerText = ref("");
const pendingConfirm = ref<AgentEvent | null>(null);
const confirmBusy = ref(false);
let abortController: AbortController | null = null;

const dayCount = computed(() => {
  const start = new Date(formState.startDate);
  const end = new Date(formState.endDate);
  const diff = end.getTime() - start.getTime();
  return Number.isNaN(diff) ? 0 : Math.max(Math.floor(diff / 86400000) + 1, 0);
});

function togglePreference(list: string[], value: string) {
  const idx = list.indexOf(value);
  if (idx >= 0) {
    list.splice(idx, 1);
  } else {
    list.push(value);
  }
}

function getBackendErrorMessage(data: unknown): string | null {
  if (!data || typeof data !== "object" || !("detail" in data)) {
    return null;
  }

  const detail = data.detail;
  if (typeof detail === "string") {
    return detail;
  }
  if (detail && typeof detail === "object" && "message" in detail) {
    return typeof detail.message === "string" ? detail.message : null;
  }
  return null;
}

function describeEvent(event: AgentEvent): string {
  switch (event.type) {
    case "session_start":
      return "会话开始";
    case "turn_start":
      return `第 ${event.iteration ?? "-"} 轮思考`;
    case "turn_end":
      return `第 ${event.iteration ?? "-"} 轮结束`;
    case "tool_execution_start":
      return `调用工具 ${event.tool_name ?? ""}`;
    case "tool_execution_end":
      return `工具完成 ${event.tool_name ?? ""}${event.ok === false ? "（失败）" : ""}`;
    case "submit_rejected":
      return `提交被拒绝：${event.reason ?? ""}`;
    case "submit_accepted":
      return "行程草稿已提交";
    case "enrich_progress":
      return event.reason || `补充阶段：${String(event.data?.stage ?? "")}`;
    case "tool_confirm_required":
      return `等待确认工具 ${event.tool_name ?? ""}`;
    case "tool_denied":
      return `工具被拒绝 ${event.tool_name ?? ""}：${event.reason ?? ""}`;
    case "steer_received":
      return `已接收纠偏：${event.reason ?? ""}`;
    case "context_compacted":
      return "上下文已压缩";
    case "phase_start":
      return `进入阶段：${String(event.data?.phase ?? event.reason ?? "")}`;
    case "phase_end":
      return `阶段结束：${String(event.data?.phase ?? "")}${event.ok === false ? "（未完成）" : ""}`;
    case "verify_retry":
      return `校验未通过，回环重规划：${event.reason ?? ""}`;
    case "session_end":
      return `会话结束（${String(event.data?.status ?? "done")}）`;
    case "error":
      return `错误：${event.reason ?? "unknown"}`;
    default:
      return event.type;
  }
}

async function handleCancel() {
  if (!currentSessionId.value) {
    abortController?.abort();
    return;
  }
  try {
    await cancelAgentSession(currentSessionId.value);
    abortController?.abort();
    streamStatus.value = "已请求取消…";
    pendingConfirm.value = null;
    message.info("已请求取消，正在停止 agent。");
  } catch (error) {
    console.error(error);
    abortController?.abort();
    message.warning("取消请求发送失败，已尝试中断浏览器连接。");
  }
}

async function handleSteer() {
  if (!currentSessionId.value || !steerText.value.trim()) {
    return;
  }
  try {
    await steerAgentSession(currentSessionId.value, steerText.value.trim());
    message.success("纠偏已发送，将在下一轮生效。");
    steerText.value = "";
  } catch (error) {
    console.error(error);
    message.error("发送纠偏失败，请确认会话仍在运行。");
  }
}

async function handleConfirm(approved: boolean) {
  if (!currentSessionId.value || !pendingConfirm.value?.tool_call_id) {
    return;
  }
  confirmBusy.value = true;
  try {
    await confirmAgentTool(
      currentSessionId.value,
      pendingConfirm.value.tool_call_id,
      approved,
    );
    message.success(approved ? "已批准执行工具。" : "已拒绝该工具。");
    pendingConfirm.value = null;
  } catch (error) {
    console.error(error);
    message.error("确认失败，可能已超时或已处理。");
  } finally {
    confirmBusy.value = false;
  }
}

async function handleSubmit() {
  const payload: TripRequestPayload = {
    destination: formState.destination,
    start_date: formState.startDate,
    end_date: formState.endDate,
    travelers: formState.travelers,
    budget: formState.budget,
    preferences: formState.preferences,
    pace: formState.pace,
    dietary_preferences: formState.dietaryPreferences,
    hotel_level: formState.hotelLevel,
    intercity_mode: formState.intercityMode,
    local_transport: formState.localTransport,
    special_notes: formState.notes,
  };

  isSubmitting.value = true;
  liveEvents.value = [];
  currentSessionId.value = null;
  pendingConfirm.value = null;
  steerText.value = "";
  streamStatus.value = "正在连接事件流…";
  abortController = new AbortController();

  try {
    const itinerary = await generateTripStream(payload, {
      signal: abortController.signal,
      onMessage: (msg) => {
        if (msg.channel === "meta") {
          currentSessionId.value = msg.session_id;
          streamStatus.value = `会话 ${msg.session_id}（${msg.kind}）`;
        } else if (msg.channel === "agent_event") {
          liveEvents.value = [...liveEvents.value, msg.event];
          streamStatus.value = describeEvent(msg.event);
          if (msg.event.type === "tool_confirm_required") {
            pendingConfirm.value = msg.event;
          } else if (
            msg.event.type === "tool_execution_start" ||
            msg.event.type === "tool_denied" ||
            msg.event.type === "session_end"
          ) {
            if (
              pendingConfirm.value &&
              pendingConfirm.value.tool_call_id === msg.event.tool_call_id
            ) {
              pendingConfirm.value = null;
            }
          }
        } else if (msg.channel === "itinerary") {
          streamStatus.value = "行程已生成，正在跳转…";
          pendingConfirm.value = null;
        } else if (msg.channel === "error") {
          streamStatus.value = msg.message;
          pendingConfirm.value = null;
        } else if (msg.channel === "done") {
          if (!streamStatus.value.includes("取消")) {
            streamStatus.value = streamStatus.value || "事件流结束";
          }
          pendingConfirm.value = null;
        }
      },
    });
    message.success("行程生成成功，已切换到结果页。");
    emit("generated", itinerary);
  } catch (error) {
    console.error(error);
    if (axios.isAxiosError(error)) {
      if (error.code === "ECONNABORTED") {
        message.error("行程生成超时，模型返回较慢，请稍后再试。");
      } else if (error.response) {
        const backendMessage = getBackendErrorMessage(error.response.data);
        message.error(backendMessage ?? `行程生成失败：后端返回 ${error.response.status}。`);
      } else {
        message.error("行程生成失败，请检查前端到后端的连接。");
      }
    } else if (error instanceof TripStreamError) {
      if (error.code === "cancelled") {
        message.info("已取消本次生成。");
      } else {
        message.error(error.message);
      }
    } else if (error instanceof DOMException && error.name === "AbortError") {
      message.info("已中断本次生成。");
    } else {
      message.error("行程生成失败，请检查后端地址或服务状态。");
    }
  } finally {
    isSubmitting.value = false;
    abortController = null;
    pendingConfirm.value = null;
  }
}
</script>

<template>
  <section class="home-page">
    <!-- 目的地与日期 -->
    <div class="ios-card">
      <div class="ios-card__header">
        <span class="ios-card__icon">📍</span>
        <span class="ios-card__title">目的地与日期</span>
      </div>

      <div class="ios-form-row">
        <div class="ios-field ios-field--full">
          <label class="ios-label">目的地城市</label>
          <input v-model="formState.destination" class="ios-input" placeholder="请输入目的地" />
        </div>
      </div>

      <div class="ios-form-row ios-form-row--3col">
        <div class="ios-field">
          <label class="ios-label">开始日期</label>
          <input v-model="formState.startDate" class="ios-input" />
        </div>
        <div class="ios-field">
          <label class="ios-label">结束日期</label>
          <input v-model="formState.endDate" class="ios-input" />
        </div>
        <div class="ios-field">
          <label class="ios-label">人数</label>
          <input v-model.number="formState.travelers" type="number" class="ios-input" min="1" />
        </div>
      </div>

      <div class="ios-info-row">
        <span class="ios-info-label">旅行天数</span>
        <span class="ios-badge">{{ dayCount }} 天</span>
      </div>
    </div>

    <!-- 偏好设置 -->
    <div class="ios-card">
      <div class="ios-card__header">
        <span class="ios-card__icon">⚙️</span>
        <span class="ios-card__title">偏好设置</span>
      </div>

      <div class="ios-form-row ios-form-row--3col">
        <div class="ios-field">
          <label class="ios-label">节奏偏好</label>
          <select v-model="formState.pace" class="ios-select">
            <option value="轻松">轻松</option>
            <option value="适中">适中</option>
            <option value="紧凑">紧凑</option>
          </select>
        </div>
        <div class="ios-field">
          <label class="ios-label">住宿偏好</label>
          <select v-model="formState.hotelLevel" class="ios-select">
            <option value="舒适型">舒适型</option>
            <option value="高档型">高档型</option>
            <option value="经济型">经济型</option>
          </select>
        </div>
        <div class="ios-field">
          <label class="ios-label">预算（元）</label>
          <input v-model.number="formState.budget" type="number" class="ios-input" min="0" />
        </div>
      </div>

      <div class="ios-form-row ios-form-row--3col" style="margin-top: 16px">
        <div class="ios-field">
          <label class="ios-label">城际出行</label>
          <select v-model="formState.intercityMode" class="ios-select">
            <option value="高铁">高铁</option>
            <option value="飞机">飞机</option>
            <option value="自驾">自驾</option>
            <option value="未定">未定</option>
          </select>
        </div>
        <div class="ios-field">
          <label class="ios-label">市内交通</label>
          <select v-model="formState.localTransport" class="ios-select">
            <option value="公共交通优先">公共交通优先</option>
            <option value="打车">打车</option>
            <option value="自驾">自驾</option>
            <option value="步行+公交">步行+公交</option>
          </select>
        </div>
        <div class="ios-field" />
      </div>

      <div class="ios-field" style="margin-top: 16px">
        <label class="ios-label">旅行偏好</label>
        <div class="ios-chips">
          <button
            v-for="opt in preferenceOptions"
            :key="opt"
            :class="['ios-chip', { 'ios-chip--active': formState.preferences.includes(opt) }]"
            @click="togglePreference(formState.preferences, opt)"
          >
            {{ opt }}
          </button>
        </div>
      </div>

      <div class="ios-field" style="margin-top: 16px">
        <label class="ios-label">饮食偏好</label>
        <div class="ios-chips">
          <button
            v-for="opt in dietaryOptions"
            :key="opt"
            :class="['ios-chip', { 'ios-chip--active': formState.dietaryPreferences.includes(opt) }]"
            @click="togglePreference(formState.dietaryPreferences, opt)"
          >
            {{ opt }}
          </button>
        </div>
      </div>
    </div>

    <!-- 额外要求 -->
    <div class="ios-card">
      <div class="ios-card__header">
        <span class="ios-card__icon">💬</span>
        <span class="ios-card__title">额外要求</span>
      </div>
      <textarea
        v-model="formState.notes"
        class="ios-textarea"
        rows="3"
        placeholder="输入想要保留的偏好、节奏和备注"
      />
    </div>

    <!-- Agent 过程时间线 -->
    <div v-if="isSubmitting || liveEvents.length" class="ios-card timeline-card">
      <div class="ios-card__header">
        <span class="ios-card__icon">🛰️</span>
        <span class="ios-card__title">Agent 过程</span>
      </div>
      <div class="timeline-meta">
        <span>{{ streamStatus || "等待事件…" }}</span>
        <span v-if="currentSessionId" class="session-id">{{ currentSessionId }}</span>
      </div>

      <div v-if="pendingConfirm" class="hitl-box">
        <div class="hitl-box__title">需要确认工具执行</div>
        <div class="hitl-box__detail">
          工具：{{ pendingConfirm.tool_name }}
        </div>
        <div v-if="pendingConfirm.args_summary" class="hitl-box__detail">
          参数：{{ pendingConfirm.args_summary }}
        </div>
        <div v-if="pendingConfirm.reason" class="hitl-box__detail">
          原因：{{ pendingConfirm.reason }}
        </div>
        <div class="hitl-box__actions">
          <button
            class="ios-button ios-button--primary hitl-btn"
            :disabled="confirmBusy"
            @click="handleConfirm(true)"
          >
            批准
          </button>
          <button
            class="ios-button ios-button--ghost hitl-btn"
            :disabled="confirmBusy"
            @click="handleConfirm(false)"
          >
            拒绝
          </button>
        </div>
      </div>

      <div v-if="isSubmitting && currentSessionId" class="steer-box">
        <label class="ios-label">中途纠偏（steer）</label>
        <div class="steer-row">
          <input
            v-model="steerText"
            class="ios-input"
            placeholder="例如：预算改成 2000，少安排夜场"
            @keyup.enter="handleSteer"
          />
          <button class="ios-button ios-button--ghost hitl-btn" @click="handleSteer">
            发送
          </button>
        </div>
      </div>

      <ol class="timeline-list">
        <li v-for="(event, index) in liveEvents" :key="`${event.type}-${index}-${event.timestamp}`">
          <div class="timeline-item__title">{{ describeEvent(event) }}</div>
          <div v-if="event.args_summary" class="timeline-item__detail">
            参数：{{ event.args_summary }}
          </div>
          <div v-if="event.result_summary" class="timeline-item__detail">
            结果：{{ event.result_summary }}
          </div>
          <div v-if="event.latency_ms != null" class="timeline-item__detail">
            耗时：{{ event.latency_ms }} ms
          </div>
        </li>
      </ol>
    </div>

    <!-- 提交 -->
    <div class="submit-area">
      <div class="submit-actions">
        <button
          class="ios-button ios-button--primary"
          :disabled="isSubmitting"
          @click="handleSubmit"
        >
          {{ isSubmitting ? "正在生成中..." : "开始规划" }}
        </button>
        <button
          v-if="isSubmitting"
          class="ios-button ios-button--ghost"
          @click="handleCancel"
        >
          取消
        </button>
      </div>
      <p class="submit-hint">
        生成中可确认 web_search、发送纠偏；也可用
        <code>GET /trip/sessions/{'{session_id}'}</code> 回看完整事件。
      </p>
    </div>
  </section>
</template>

<style scoped>
.home-page {
  display: grid;
  gap: 12px;
}

/* iOS 卡片 */
.ios-card {
  padding: 20px;
  border-radius: 12px;
  background: #FFFFFF;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.ios-card__header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
  padding-bottom: 12px;
  border-bottom: 0.5px solid rgba(0, 0, 0, 0.06);
}

.ios-card__icon {
  font-size: 17px;
}

.ios-card__title {
  font-size: 15px;
  font-weight: 600;
  color: #1C1C1E;
}

/* iOS 表单 */
.ios-form-row {
  display: grid;
  gap: 12px;
}

.ios-form-row--3col {
  grid-template-columns: repeat(3, 1fr);
}

.ios-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ios-field--full {
  grid-column: 1 / -1;
}

.ios-label {
  font-size: 13px;
  font-weight: 500;
  color: #8E8E93;
}

.ios-input,
.ios-select {
  height: 36px;
  padding: 0 12px;
  border: 1px solid #D1D1D6;
  border-radius: 8px;
  background: #FFFFFF;
  font-size: 15px;
  color: #1C1C1E;
  outline: none;
  transition: border-color 0.2s ease;
}

.ios-input:focus,
.ios-select:focus {
  border-color: #007AFF;
}

.ios-textarea {
  width: 100%;
  padding: 10px 12px;
  border: 1px solid #D1D1D6;
  border-radius: 8px;
  background: #FFFFFF;
  font-size: 15px;
  color: #1C1C1E;
  outline: none;
  resize: vertical;
  transition: border-color 0.2s ease;
  font-family: inherit;
}

.ios-textarea:focus {
  border-color: #007AFF;
}

/* iOS 信息行 */
.ios-info-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 0.5px solid rgba(0, 0, 0, 0.06);
}

.ios-info-label {
  font-size: 13px;
  color: #8E8E93;
}

.ios-badge {
  display: inline-flex;
  align-items: center;
  padding: 4px 12px;
  border-radius: 20px;
  background: #007AFF;
  color: #FFFFFF;
  font-size: 13px;
  font-weight: 600;
}

/* iOS Chip 标签 */
.ios-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.ios-chip {
  border: 1px solid #D1D1D6;
  border-radius: 20px;
  padding: 6px 14px;
  background: #FFFFFF;
  font-size: 13px;
  color: #1C1C1E;
  cursor: pointer;
  transition: all 0.2s ease;
}

.ios-chip:active {
  transform: scale(0.97);
}

.ios-chip--active {
  border-color: #007AFF;
  background: #007AFF;
  color: #FFFFFF;
}

/* iOS 按钮 */
.ios-button {
  border: none;
  border-radius: 12px;
  padding: 14px 32px;
  font-size: 17px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.2s ease;
}

.ios-button:active {
  transform: scale(0.97);
}

.ios-button--primary {
  background: #007AFF;
  color: #FFFFFF;
}

.ios-button--primary:disabled {
  opacity: 0.5;
  cursor: wait;
}

.ios-button--ghost {
  background: #F2F2F7;
  color: #1C1C1E;
}

.submit-actions {
  display: flex;
  justify-content: center;
  gap: 12px;
  flex-wrap: wrap;
}

/* 提交区 */
.submit-area {
  text-align: center;
  padding: 8px 0;
}

.submit-hint {
  margin-top: 10px;
  font-size: 13px;
  color: #8E8E93;
}

.submit-hint code {
  font-size: 12px;
}

.timeline-meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  font-size: 13px;
  color: #8E8E93;
}

.session-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.timeline-list {
  margin: 0;
  padding-left: 18px;
  display: grid;
  gap: 10px;
  max-height: 280px;
  overflow: auto;
}

.timeline-item__title {
  font-size: 14px;
  font-weight: 600;
  color: #1C1C1E;
}

.timeline-item__detail {
  margin-top: 2px;
  font-size: 12px;
  color: #8E8E93;
  word-break: break-word;
}

.hitl-box,
.steer-box {
  margin-bottom: 14px;
  padding: 12px;
  border-radius: 10px;
  background: #F2F2F7;
}

.hitl-box__title {
  font-size: 14px;
  font-weight: 600;
  color: #1C1C1E;
  margin-bottom: 6px;
}

.hitl-box__detail {
  font-size: 12px;
  color: #8E8E93;
  margin-bottom: 4px;
  word-break: break-word;
}

.hitl-box__actions,
.steer-row {
  display: flex;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.hitl-btn {
  padding: 8px 16px;
  font-size: 14px;
}

.steer-row .ios-input {
  flex: 1;
  min-width: 180px;
}

@media (max-width: 768px) {
  .ios-form-row--3col {
    grid-template-columns: 1fr;
  }
}
</style>
