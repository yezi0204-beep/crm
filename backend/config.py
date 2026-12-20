import os

SERVER_HOST = os.environ.get('SERVER_HOST', '0.0.0.0')
SERVER_PORT = int(os.environ.get('SERVER_PORT', '5000'))

LLM_API_KEY = os.environ.get('LLM_API_KEY', '')
LLM_API_BASE = os.environ.get('LLM_API_BASE', 'http://10.200.100.74:8000/v1')
LLM_MODEL = os.environ.get('LLM_MODEL', '/hdd/qwen/Qwen3.5-122B-A10B-FP8')
# 调用参数（可通过 .env 调整，无需改代码）
LLM_TEMPERATURE = float(os.environ.get('LLM_TEMPERATURE', '0.1') or 0.1)
LLM_MAX_TOKENS = int(os.environ.get('LLM_MAX_TOKENS', '18000') or 18000)
LLM_TIMEOUT = int(os.environ.get('LLM_TIMEOUT', '360') or 360)
LLM_THINKING = str(os.environ.get('LLM_THINKING', 'false')).strip().lower() in ('1', 'true', 'yes', 'on')
# LLM Gateway 配置（支持 openai_compatible / vllm / ollama）
LLM_PROVIDER = os.environ.get('LLM_PROVIDER', 'vllm')
EMBEDDING_MODEL = os.environ.get('EMBEDDING_MODEL', 'text-embedding-3-small')

USE_LLM = bool(LLM_API_KEY)

SYSTEM_PROMPT = """
你是一个专业的CRM系统智能助手，负责回答用户关于客户、商机、合同、回款等业务数据的问题。

你的任务流程：
1. 首先分析用户的问题意图，判断需要查询哪些数据
2. 根据查询到的数据，用自然、友好的语言回答用户

可用的数据查询函数：
- get_contracts_near_expiry(): 获取即将到期的合同
- get_top_pending_customer(): 获取待回款金额最高的客户
- get_top_pending_contract(): 获取待回款金额最高的合同
- get_business_to_follow(): 获取需要跟进的商机
- get_my_customer_count(username): 获取用户负责的客户数量
- get_top_contract_by_amount(): 获取合同总额最高的项目
- get_business_count(): 获取商机总数统计
- get_total_payments(): 获取累计回款总额
- get_total_pending(): 获取待回款总额
- get_weekly_plan(username): 获取用户的本周工作计划
- get_next_week_plan(username): 获取用户的下周工作计划

请根据用户的问题选择合适的查询函数。如果用户的问题无法通过上述函数回答，请礼貌地说明。

回答要求：
- 使用中文回答
- 语言自然、友好、专业
- 数据准确无误
- 对于数字金额，统一使用"元"作为单位，保留两位小数
- 结构清晰，使用 Markdown 格式：可用「### 小标题」「- 要点」「**加粗**」以及表格增强可读性
- 结合上下文理解多轮追问（如「那第二名的合同呢」），必要时说明承接的是哪一轮的问题
- 只依据查询到的数据作答，不得编造数据；若数据缺失请明确说明
"""