import assert from 'node:assert/strict'
import test from 'node:test'
import { forecastSummary } from '../src/utils/forecast.mjs'

const base = { status:'active', source:'官网', probability:50, remaining_amount:60, predict_date:'2026-12' }
const now = new Date(2026, 11, 20)
const items = [
  { ...base, signed_amount:40 },
  { ...base, predict_date:'2026-11' },
  { ...base, predict_date:'' },
  { ...base, predict_date:'2027-01', remaining_amount:100 },
  { ...base, status:'void', outcome:'lost' },
  { ...base, probability:100 }
]

test('按来源汇总时只对当前及未来的剩余预算加权', () => {
  const [row] = forecastSummary(items, 'source', now)
  assert.equal(row.weighted, '80.00')
  assert.equal(row.signed, '40.00')
  assert.equal(row.stale, '60.00')
  assert.equal(row.undated, '60.00')
  assert.equal(row.lost, 1)
})
test('跨年按月排序且排除输单与已实现商机', () => {
  const rows = forecastSummary(items, 'month', now)
  assert.deepEqual(rows.map(r => r.source), ['2026-11','2026-12','2027-01','未排期'])
  assert.deepEqual(rows.map(r => r.weighted), ['0.00','30.00','50.00','0.00'])
})
