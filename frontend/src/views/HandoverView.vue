<template>
  <section class="page handover-page">
    <header class="page-head">
      <div>
        <h2>岩样移交</h2>
        <p class="page-desc">
          一件实物对应一条交付件：来源孔 + 岩样记录 + 可受理袋标。同号异孔分别列示，
          清单下载重试回到同一张单，受理以实物为唯一依据。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="button" data-testid="open-manifest" @click="openManifestDialog">
          生成移交清单
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">交付件</span>
        <strong class="stat-value">{{ deliveries.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待移交</span>
        <strong class="stat-value">{{ countByStatus('待移交') }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已受理</span>
        <strong class="stat-value">{{ countByStatus('已受理') }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">需复核原袋标</span>
        <strong class="stat-value">{{ needsOriginalLabelReview }}</strong>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="reloadDeliveries">
      <label class="filter-item">
        <span>来源孔</span>
        <input v-model="filters.borehole" data-testid="filter-borehole" placeholder="如 BH-23" />
      </label>
      <label class="filter-item">
        <span>岩样编号</span>
        <input v-model="filters.rock_sample_no" data-testid="filter-rock" placeholder="如 R-55" />
      </label>
      <label class="filter-item">
        <span>袋标号</span>
        <input v-model="filters.label_no" data-testid="filter-label" placeholder="如 R-56（含历史版本）" />
      </label>
      <button class="btn" type="submit" data-testid="query-deliveries">查询</button>
      <button class="btn ghost" type="button" data-testid="reset-deliveries" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th>交付件</th>
          <th>来源孔</th>
          <th>岩样编号</th>
          <th>岩样记录ID</th>
          <th>岩石名称</th>
          <th>可受理袋标</th>
          <th>历史袋标</th>
          <th>状态</th>
          <th>受理依据</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="delivery in deliveries"
          :key="delivery.delivery_id"
          :data-testid="`delivery-${delivery.delivery_id}`"
        >
          <td><code>{{ delivery.delivery_id }}</code></td>
          <td>{{ delivery.borehole }}</td>
          <td>{{ delivery.rock_sample_no }}</td>
          <td>{{ delivery.rock_sample_id }}</td>
          <td>{{ delivery.rock_name || '—' }}</td>
          <td>
            <template v-if="delivery.current_label">
              {{ delivery.current_label.label_no }}
              <span class="muted">（第{{ delivery.current_label.version }}版）</span>
            </template>
            <span v-else class="error-text">无</span>
          </td>
          <td>
            <span
              v-for="label in staleLabels(delivery)"
              :key="label.label_id"
              class="label-chip"
            >{{ label.label_no }} · {{ label.status }}</span>
            <span v-if="!staleLabels(delivery).length" class="muted">—</span>
          </td>
          <td>{{ delivery.status }}</td>
          <td>
            <template v-if="delivery.acceptance">
              <div>{{ delivery.acceptance.manifest_no }}</div>
              <div class="muted">{{ delivery.acceptance.lab_test_no }}</div>
              <div v-if="delivery.acceptance.review_original_label" class="warn-text" data-testid="needs-review">
                待复核原袋标 {{ delivery.acceptance.scanned_label }}
              </div>
            </template>
            <span v-else class="muted">—</span>
          </td>
          <td class="row-actions">
            <button class="link" type="button" :data-testid="`trace-${delivery.delivery_id}`" @click="showTrace(delivery.delivery_id)">
              回查依据
            </button>
            <button
              v-if="delivery.acceptance && delivery.acceptance.review_original_label"
              class="link"
              type="button"
              :data-testid="`review-${delivery.delivery_id}`"
              @click="openReview(delivery)"
            >
              复核原袋标
            </button>
          </td>
        </tr>
        <tr v-if="!deliveries.length">
          <td colspan="10" class="empty-state">没有匹配的交付件</td>
        </tr>
      </tbody>
    </table></div>

    <section class="panel">
      <header class="panel-head">
        <h3>移交清单</h3>
        <button class="btn ghost" type="button" @click="reloadManifests">刷新</button>
      </header>
      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th>清单号</th>
            <th>来源孔</th>
            <th>生成时间</th>
            <th>条目</th>
            <th>已接收</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="manifest in manifests" :key="manifest.manifest_no" :data-testid="`manifest-${manifest.manifest_no}`">
            <td><code>{{ manifest.manifest_no }}</code></td>
            <td>{{ boreholesOf(manifest) }}</td>
            <td>{{ manifest.created_at }}</td>
            <td>{{ manifest.item_count }}</td>
            <td>{{ manifest.accepted_count }}</td>
            <td>{{ manifest.status }}</td>
            <td class="row-actions">
              <button class="link" type="button" @click="selectManifest(manifest.manifest_no)">查看</button>
              <button class="link" type="button" :data-testid="`download-${manifest.manifest_no}`" @click="download(manifest.manifest_no)">
                下载
              </button>
            </td>
          </tr>
          <tr v-if="!manifests.length">
            <td colspan="7" class="empty-state">还没有移交清单</td>
          </tr>
        </tbody>
      </table></div>
    </section>

    <section v-if="activeManifest" class="panel" data-testid="manifest-detail">
      <header class="panel-head">
        <h3>清单 {{ activeManifest.manifest_no }}</h3>
        <span class="muted">request_key：{{ activeManifest.request_key }}</span>
      </header>
      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th>来源孔</th>
            <th>岩样记录ID</th>
            <th>岩样编号</th>
            <th>出单袋标</th>
            <th>袋标状态</th>
            <th>受理</th>
            <th>扫描袋标</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in activeManifest.items" :key="item.delivery_id" :data-testid="`manifest-item-${item.delivery_id}`">
            <td>{{ item.borehole }}</td>
            <td>{{ item.rock_sample_id }}</td>
            <td>{{ item.rock_sample_no }}</td>
            <td>{{ item.label_no }}（第{{ item.label_version }}版）</td>
            <td>{{ item.label_status }}</td>
            <td>
              <span v-if="acceptanceFor(item.delivery_id)" class="muted">
                {{ acceptanceFor(item.delivery_id)?.manifest_no }}
              </span>
              <form v-else class="accept-form" @submit.prevent="submitAccept(item)">
                <input
                  v-model="scanValues[item.delivery_id]"
                  :data-testid="`scan-${item.delivery_id}`"
                  :placeholder="`扫描袋标，如 ${item.label_no}`"
                />
                <button class="btn" type="submit" :data-testid="`accept-${item.delivery_id}`">接收</button>
              </form>
            </td>
            <td>{{ acceptanceFor(item.delivery_id)?.scanned_label ?? '—' }}</td>
          </tr>
        </tbody>
      </table></div>
      <p v-if="acceptFeedback" :class="acceptFeedback.ok ? 'ok-text' : 'error-text'" data-testid="accept-feedback">
        {{ acceptFeedback.message }}
      </p>
    </section>

    <div v-if="trace" class="modal-backdrop" data-testid="trace-modal" @click.self="trace = null">
      <div class="modal">
        <h3>回查 {{ trace.delivery_id }}</h3>
        <dl class="trace-grid">
          <dt>来源孔</dt><dd>{{ trace.borehole }}</dd>
          <dt>岩样记录</dt>
          <dd>ID {{ trace.rock_sample_id }} · {{ trace.rock_sample_no }} · {{ trace.rock_name }}</dd>
          <dt>原鉴定状态</dt><dd>{{ trace.rock_sample_record?.['status'] ?? trace.source_status }}</dd>
          <dt>袋标版本</dt>
          <dd>
            <div v-for="label in trace.labels" :key="label.label_id">
              {{ label.label_no }}（第{{ label.version }}版）· {{ label.status }}
              <span v-if="label.note" class="muted">{{ label.note }}</span>
            </div>
          </dd>
          <dt>涉及清单</dt><dd>{{ trace.manifests.join('、') || '—' }}</dd>
          <dt>试验记录</dt>
          <dd>
            <div v-for="test in trace.lab_tests" :key="String(test.id)">
              {{ test['试验编号'] }} · 样品编号 {{ test['样品编号'] }} · {{ test['status'] }}
            </div>
            <span v-if="!trace.lab_tests.length" class="muted">—</span>
          </dd>
          <dt>受理依据</dt>
          <dd v-if="trace.acceptance">
            清单 {{ trace.acceptance.manifest_no }}，扫描袋标 {{ trace.acceptance.scanned_label }}，
            受理袋标 {{ trace.acceptance.label_no }}（第{{ trace.acceptance.label_version }}版），
            {{ trace.acceptance.accepted_at }}
            <div v-if="trace.acceptance.review_original_label" class="warn-text">尚待复核原袋标</div>
            <div v-else-if="trace.acceptance.reviewed_by" class="ok-text">
              已由 {{ trace.acceptance.reviewed_by }} 复核：{{ trace.acceptance.review_note || '已确认' }}
            </div>
          </dd>
          <dd v-else class="muted">尚未受理</dd>
        </dl>
        <div class="page-actions">
          <button class="btn" type="button" @click="trace = null">关闭</button>
        </div>
      </div>
    </div>

    <div v-if="showManifestDialog" class="modal-backdrop" data-testid="manifest-modal">
      <form class="modal" @submit.prevent="submitManifest">
        <h3>生成移交清单</h3>
        <p class="muted">
          request_key 标识本次交付。下载中断后用同一个 request_key 重试，会取回同一张清单，
          不会把同号异孔重新筛进来。
        </p>
        <label class="create-field">
          <span>request_key</span>
          <input v-model="manifestForm.requestKey" data-testid="manifest-request-key" required />
        </label>
        <label class="create-field">
          <span>来源孔（逗号分隔，留空表示全部）</span>
          <input v-model="manifestForm.boreholes" data-testid="manifest-boreholes" placeholder="BH-23, BH-28" />
        </label>
        <label class="create-field">
          <span>制单人</span>
          <input v-model="manifestForm.createdBy" data-testid="manifest-created-by" />
        </label>
        <p class="muted">将包含：{{ previewDeliveries.map((item) => `${item.borehole}/${item.rock_sample_no}`).join('、') || '无匹配交付件' }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showManifestDialog = false">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-manifest" :disabled="creatingManifest">
            {{ creatingManifest ? '生成中…' : '确认生成' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="reviewTarget" class="modal-backdrop" data-testid="review-modal">
      <form class="modal" @submit.prevent="submitReview">
        <h3>复核原袋标</h3>
        <p>
          该件受理时扫描的是 {{ reviewTarget.acceptance?.scanned_label }}，而当前袋标为
          {{ reviewTarget.current_label?.label_no }}。既有试验 {{ reviewTarget.acceptance?.lab_test_no }}
          按原袋标录入，需确认其仍指向这件岩样。
        </p>
        <label class="create-field">
          <span>复核人</span>
          <input v-model="reviewForm.reviewer" data-testid="review-reviewer" required />
        </label>
        <label class="create-field">
          <span>复核说明</span>
          <input v-model="reviewForm.note" data-testid="review-note" placeholder="如：R-56 系现场误贴，已确认同件" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="reviewTarget = null">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-review">确认复核</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  acceptSample,
  createManifest,
  downloadManifest,
  listDeliveries,
  listManifests,
  reviewAcceptance,
  traceDelivery,
} from '@/api/handover-service'
import type { Acceptance, Delivery, DeliveryTrace, Manifest } from '@/api/handover-service'

const deliveries = ref<Delivery[]>([])
const manifests = ref<Manifest[]>([])
const activeManifest = ref<Manifest | null>(null)
const trace = ref<DeliveryTrace | null>(null)
const errorMessage = ref('')
const acceptFeedback = ref<{ ok: boolean; message: string } | null>(null)
const filters = reactive({ borehole: '', rock_sample_no: '', label_no: '' })
const scanValues = reactive<Record<string, string>>({})
const showManifestDialog = ref(false)
const creatingManifest = ref(false)
const manifestForm = reactive({ requestKey: '', boreholes: '', createdBy: '' })
const reviewTarget = ref<Delivery | null>(null)
const reviewForm = reactive({ reviewer: '', note: '' })

const needsOriginalLabelReview = computed(
  () => deliveries.value.filter((item) => item.acceptance?.review_original_label).length,
)

const previewDeliveries = computed(() => {
  const holes = manifestForm.boreholes
    .split(/[,，\s]+/)
    .map((item) => item.trim().toUpperCase())
    .filter(Boolean)
  return deliveries.value.filter(
    (item) => !holes.length || holes.includes(item.borehole.toUpperCase()),
  )
})

function countByStatus(status: string) {
  return deliveries.value.filter((item) => item.status === status).length
}

function staleLabels(delivery: Delivery) {
  return delivery.labels.filter((label) => label.status !== '当前')
}

function boreholesOf(manifest: Manifest) {
  return [...new Set(manifest.items.map((item) => item.borehole))].join('、')
}

function acceptanceFor(deliveryId: string): Acceptance | null {
  return deliveries.value.find((item) => item.delivery_id === deliveryId)?.acceptance ?? null
}

async function reloadDeliveries() {
  errorMessage.value = ''
  try {
    deliveries.value = await listDeliveries(filters)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交付件读取失败'
  }
}

async function reloadManifests() {
  try {
    manifests.value = await listManifests()
    if (activeManifest.value) {
      const current = manifests.value.find((item) => item.manifest_no === activeManifest.value?.manifest_no)
      if (current) activeManifest.value = current
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '清单读取失败'
  }
}

function resetFilters() {
  filters.borehole = ''
  filters.rock_sample_no = ''
  filters.label_no = ''
  void reloadDeliveries()
}

async function showTrace(deliveryId: string) {
  errorMessage.value = ''
  try {
    trace.value = await traceDelivery(deliveryId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回查失败'
  }
}

function selectManifest(manifestNo: string) {
  activeManifest.value = manifests.value.find((item) => item.manifest_no === manifestNo) ?? null
}

function openManifestDialog() {
  manifestForm.requestKey = `handover-${Date.now()}`
  manifestForm.boreholes = ''
  manifestForm.createdBy = ''
  showManifestDialog.value = true
}

async function submitManifest() {
  creatingManifest.value = true
  errorMessage.value = ''
  try {
    const holes = manifestForm.boreholes
      .split(/[,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    const manifest = await createManifest({
      request_key: manifestForm.requestKey,
      boreholes: holes,
      created_by: manifestForm.createdBy,
    })
    showManifestDialog.value = false
    await Promise.all([reloadManifests(), reloadDeliveries()])
    activeManifest.value = manifests.value.find((item) => item.manifest_no === manifest.manifest_no)
      ?? manifest
    acceptFeedback.value = {
      ok: true,
      message: manifest.reused
        ? `request_key 已存在，取回原清单 ${manifest.manifest_no}（条目未改变）`
        : `已生成清单 ${manifest.manifest_no}`,
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '生成清单失败'
  } finally {
    creatingManifest.value = false
  }
}

async function download(manifestNo: string) {
  errorMessage.value = ''
  try {
    await downloadManifest(manifestNo)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '下载失败'
  }
}

async function submitAccept(item: Manifest['items'][number]) {
  if (!activeManifest.value) return
  errorMessage.value = ''
  acceptFeedback.value = null
  try {
    const result = await acceptSample({
      manifest_no: activeManifest.value.manifest_no,
      delivery_id: item.delivery_id,
      scanned_label: scanValues[item.delivery_id] ?? '',
      borehole: item.borehole,
    })
    acceptFeedback.value = { ok: result.ok, message: result.message }
    if (result.ok) scanValues[item.delivery_id] = ''
    await Promise.all([reloadDeliveries(), reloadManifests()])
    activeManifest.value = manifests.value.find(
      (manifest) => manifest.manifest_no === activeManifest.value?.manifest_no,
    ) ?? activeManifest.value
  } catch (error) {
    acceptFeedback.value = {
      ok: false,
      message: error instanceof Error ? error.message : '接收失败',
    }
  }
}

function openReview(delivery: Delivery) {
  reviewTarget.value = delivery
  reviewForm.reviewer = ''
  reviewForm.note = ''
}

async function submitReview() {
  const acceptance = reviewTarget.value?.acceptance
  if (!acceptance) return
  errorMessage.value = ''
  try {
    await reviewAcceptance(acceptance.acceptance_id, {
      reviewer: reviewForm.reviewer,
      note: reviewForm.note,
      confirmed: true,
    })
    reviewTarget.value = null
    await reloadDeliveries()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复核失败'
  }
}

onMounted(async () => {
  await Promise.all([reloadDeliveries(), reloadManifests()])
})
</script>
