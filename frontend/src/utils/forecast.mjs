export function forecastSummary(items, groupBy, now = new Date()) {
  const current = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0')
  const groups = new Map()
  for (const b of items) {
    const raw = String(b.predict_date || '').slice(0,7)
    const month = /^\d{4}-(0[1-9]|1[0-2])$/.test(raw) ? raw : ''
    const source = groupBy === 'month' ? month || '未排期' : b.source || '未填写'
    if (!groups.has(source)) groups.set(source, {source, count:0, contacted:0, lost:0, won:0, signed:0, remaining:0, weighted:0, stale:0, undated:0})
    const group = groups.get(source)
    group.count++
    if (b.first_contact) group.contacted++
    if (b.outcome === 'lost') group.lost++
    if (b.signed_amount > 0) group.won++
    group.signed += Number(b.signed_amount || 0)
    const probability = Number(b.probability || 0)
    if (b.status === 'active' && probability < 100) {
      group.remaining += Number(b.remaining_amount || 0)
      if (!month) group.undated += Number(b.remaining_amount || 0)
      else if (month < current) group.stale += Number(b.remaining_amount || 0)
      else group.weighted += Number(b.remaining_amount || 0) * Math.max(0, probability) / 100
    }
  }
  const rows = Array.from(groups.values())
  if (groupBy === 'month') rows.sort((a,b) => a.source < b.source ? -1 : a.source > b.source ? 1 : 0)
  return rows.map(g => ({
    ...g, stale:g.stale.toFixed(2), undated:g.undated.toFixed(2), signed:g.signed.toFixed(2), remaining:g.remaining.toFixed(2), weighted:g.weighted.toFixed(2)
  }))
}
