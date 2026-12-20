"""合同结算规则。由调用方管理事务及合同锁。"""


def sync_payment_total(cursor, contract_id):
    """同步回款明细合计，再按验收和收款进度判断结项。"""
    cursor.execute("SELECT SUM(amount) AS total FROM payment_records "
                   "WHERE contract_id = ? FOR UPDATE", (contract_id,))
    total = cursor.fetchone()['total'] or 0
    cursor.execute("UPDATE contracts SET paid_amt = ? WHERE id = ?", (total, contract_id))
    auto_complete_if_paid_off(cursor, contract_id, strict=True)


def auto_complete_if_paid_off(cursor, contract_id, *, strict=False):
    """仅普通合同全额验收、全额收清后自动完成，框架合同由人工结项。

    在回款新增/编辑/删除/导入及合同编辑（改合同额）后调用。
    待回款 = 收入金额(累计验收额) + 税额 - 已回款金额 = 含税收入 - 已回款；仅处理有验收记录的合同。
    """
    try:
        cursor.execute("""
            UPDATE contracts SET status='已完成'
            WHERE id=? AND status='执行中'
              AND total_amt > 0 AND COALESCE(is_framework, 0) = 0
              AND ROUND(COALESCE(paid_amt, 0), 2) >= ROUND(total_amt, 2)
              AND ROUND(COALESCE((SELECT SUM(acceptance_amount + COALESCE(tax_amount,0))
                        FROM contract_acceptances WHERE contract_id=contracts.id), 0), 2) >= ROUND(total_amt, 2)
              AND COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) > 0
              AND COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0) <= 0
        """, (contract_id,))
    except Exception as e:
        if strict:
            raise
        print(f"[auto_complete] 合同 {contract_id} 回款完成状态联动失败: {e}")
