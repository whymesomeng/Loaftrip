<script setup lang="ts">
import { onMounted, ref } from "vue";

import type { Itinerary } from "./types";
import History from "./views/History.vue";
import Home from "./views/Home.vue";
import Result from "./views/Result.vue";

const currentView = ref<"home" | "result" | "history">("home");
const latestItinerary = ref<Itinerary | null>(null);

/** 仅用于本地预览 / README 截图：访问 #demo-result 可打开示例结果页 */
const demoItinerary: Itinerary = {
  trip_id: "demo-dali-3d",
  destination: "大理",
  summary: "大理三日慢游：古城漫步、洱海骑行与喜洲慢节奏。",
  tips: ["注意防晒", "洱海生态廊道请遵守骑行规则", "尽量错峰入园"],
  estimated_budget: 3200,
  budget_breakdown: { tickets: 280, hotel: 1200, meals: 900, transport: 820 },
  days: [
    {
      day_index: 1,
      date: "2026-12-20",
      theme: "古城初见",
      spots: [
        {
          name: "大理古城",
          description: "适合傍晚散步拍照",
          address: "大理古城",
          image_url: "/images/destinations/dali.jpg",
        },
      ],
      meals: [{ name: "古城铜锅鱼", meal_type: "晚餐", address: "人民路附近" }],
      hotel: { name: "古城精品民宿", address: "大理古城内" },
      transport: [],
      notes: ["晚上在人民路走走"],
    },
    {
      day_index: 2,
      date: "2026-12-21",
      theme: "洱海风光",
      spots: [
        {
          name: "洱海生态廊道",
          description: "骑行看海",
          address: "洱海生态廊道",
          image_url: "/images/destinations/dali.jpg",
        },
      ],
      meals: [{ name: "双廊海鲜", meal_type: "午餐", address: "双廊" }],
      hotel: { name: "海景客栈", address: "才村码头附近" },
      transport: [],
      notes: ["避开正午暴晒"],
    },
    {
      day_index: 3,
      date: "2026-12-22",
      theme: "喜洲慢节奏",
      spots: [
        {
          name: "喜洲古镇",
          description: "白族建筑与扎染",
          address: "喜洲古镇",
          image_url: "/images/destinations/dali.jpg",
        },
      ],
      meals: [{ name: "喜洲粑粑", meal_type: "小吃", address: "喜洲古镇" }],
      hotel: { name: "返程日", address: "-" },
      transport: [],
      notes: ["返程前买伴手礼"],
    },
  ],
};

onMounted(() => {
  if (window.location.hash === "#demo-result") {
    latestItinerary.value = demoItinerary;
    currentView.value = "result";
  }
});

function handleGenerated(itinerary: Itinerary) {
  latestItinerary.value = itinerary;
  currentView.value = "result";
}

function openTrip(itinerary: Itinerary) {
  latestItinerary.value = itinerary;
  currentView.value = "result";
}

function updateCurrentItinerary(itinerary: Itinerary) {
  latestItinerary.value = itinerary;
  currentView.value = "result";
}
</script>

<template>
  <div class="app-shell">
    <header class="nav-bar">
      <div class="nav-bar__inner">
        <span class="nav-bar__title">智能旅行助手</span>
        <div class="nav-bar__tabs">
          <button
            :class="['nav-tab', { 'nav-tab--active': currentView === 'home' }]"
            @click="currentView = 'home'"
          >
            规划
          </button>
          <button
            :class="[
              'nav-tab',
              { 'nav-tab--active': currentView === 'result' },
              { 'nav-tab--disabled': !latestItinerary }
            ]"
            :disabled="!latestItinerary"
            @click="currentView = 'result'"
          >
            结果
          </button>
          <button
            :class="['nav-tab', { 'nav-tab--active': currentView === 'history' }]"
            @click="currentView = 'history'"
          >
            历史
          </button>
        </div>
      </div>
    </header>

    <main class="page-content">
      <Home
        v-if="currentView === 'home'"
        @generated="handleGenerated"
      />
      <Result
        v-else-if="currentView === 'result'"
        :itinerary="latestItinerary"
        @back-home="currentView = 'home'"
        @view-history="currentView = 'history'"
        @updated="updateCurrentItinerary"
      />
      <History
        v-else
        :active="currentView === 'history'"
        @open-trip="openTrip"
      />
    </main>
  </div>
</template>

<style scoped>
:global(body) {
  margin: 0;
  min-width: 320px;
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Microsoft YaHei", sans-serif;
  background: #F2F2F7;
  color: #1C1C1E;
  -webkit-font-smoothing: antialiased;
}

:global(*) {
  box-sizing: border-box;
}

.app-shell {
  min-height: 100vh;
  padding-top: 56px;
}

.nav-bar {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 100;
  background: rgba(255, 255, 255, 0.72);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 0.5px solid rgba(0, 0, 0, 0.1);
}

.nav-bar__inner {
  max-width: 1280px;
  margin: 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 20px;
  height: 56px;
}

.nav-bar__title {
  font-size: 17px;
  font-weight: 600;
  color: #1C1C1E;
}

.nav-bar__tabs {
  display: flex;
  gap: 2px;
  padding: 3px;
  border-radius: 10px;
  background: rgba(0, 0, 0, 0.04);
}

.nav-tab {
  border: none;
  border-radius: 8px;
  padding: 6px 16px;
  background: transparent;
  color: #8E8E93;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s ease;
}

.nav-tab:active {
  transform: scale(0.97);
}

.nav-tab--active {
  background: #FFFFFF;
  color: #1C1C1E;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.nav-tab--disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.page-content {
  max-width: 1280px;
  margin: 0 auto;
  padding: 20px 20px 40px;
}

@media (max-width: 768px) {
  .app-shell {
    padding-top: 52px;
  }

  .nav-bar__inner {
    height: 52px;
    padding: 0 16px;
  }

  .nav-bar__title {
    font-size: 15px;
  }

  .page-content {
    padding: 16px 16px 32px;
  }
}
</style>
