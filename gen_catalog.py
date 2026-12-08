# -*- coding: utf-8 -*-
"""
生成 1000 个企业业务接口契约（catalog.json / catalog.csv）
不追求"接口数量"，追求每个接口都有：业务语义、输入输出、风险等级、权限域、幂等语义、补偿动作。
"""
import json, csv, os, hashlib

BASE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- 动作词库
# key: 动作标识；cn: 中文动作；risk: read / write / approve
ACTIONS = {
    "detail":   ("详情", "read"),
    "query":    ("查询", "read"),
    "validate": ("校验", "read"),
    "calc":     ("试算", "read"),
    "export":   ("导出", "read"),
    "create":   ("创建", "write"),
    "submit":   ("提交", "write"),
    "update":   ("变更", "write"),
    "cancel":   ("作废", "write"),
    "archive":  ("归档", "write"),
    "reconcile":("核对", "read"),
    "notify":   ("通知", "write"),
    "sync":     ("同步", "write"),
    "approve":  ("审批", "approve"),
    "close":    ("关闭", "write"),
    "urge":     ("催办", "write"),
}

# 每类对象允许的动作，按重要性排序（生成时按顺序取，直到域配额用尽）
BY_KIND = {
    "master": ["detail", "query", "validate", "sync", "update", "export"],
    "doc":    ["detail", "query", "validate", "create", "submit", "approve", "update", "cancel", "archive", "reconcile", "calc", "export", "notify"],
    "process":["query", "detail", "create", "approve", "urge", "close", "cancel", "notify", "archive"],
    "calc":   ["calc", "validate", "query", "export"],
}

# 主线必需的接口：演示链路必须真实可调，不能被配额截断
ESSENTIAL = {
    "fin.expense.claim.validate", "fin.expense.claim.detail", "fin.expense.claim.submit",
    "fin.expense.claim.archive", "fin.expense.claim.cancel", "fin.expense.claim.update",
    "fin.expense.invoice.query", "fin.expense.policy.validate", "fin.expense.payment.detail",
    "common.project_master.detail", "common.project_master.update", "common.project_master.query",
    "common.cc_master.detail", "common.approval.create", "common.approval.query",
    "common.approval.urge", "common.approval.cancel", "common.notify.create",
    "budget.execution.detail", "budget.occupation.detail", "budget.transfer.create",
    "hr.employee.detail",
}

# ---------------------------------------------------------------- 业务域定义
# (key, 中文域, 英文前缀, 配额, owner, objects=[(en, cn, kind, fields...), ...])
DOMAINS = [
 ("fin_expense", "费控报销", "fin.expense", 88, "财务共享平台组", [
   ("claim","报销单","doc",["claim_id","employee_id","amount","project_id"]),
   ("loan","借款单","doc",["loan_id","employee_id","amount","purpose"]),
   ("travel_request","出差申请单","doc",["request_id","employee_id","city","start_date","end_date"]),
   ("invoice","发票","doc",["invoice_no","amount","vendor","invoice_date"]),
   ("policy","差旅标准","master",["employee_level","city","expense_type"]),
   ("expense_type","费用类型","master",["type_code","category"]),
   ("payment","付款单","doc",["payment_id","payee","amount","bank_account"]),
   ("approval_flow","审批流定义","process",["flow_id","business_type","org_id"]),
   ("budget_occupation","预算占用单","doc",["occupation_id","budget_id","amount"]),
   ("allocation","费用分摊单","doc",["allocation_id","claim_id","cost_center"]),
   ("voucher","记账凭证","doc",["voucher_id","period","amount"]),
   ("rejection","退单记录","process",["rejection_id","claim_id","reason"]),
   ("advance","预付款单","doc",["advance_id","employee_id","amount"]),
   ("per_diem","差旅补助标准","master",["level","city_tier","daily_amount"]),
 ]),
 ("fin_gl", "总账核算", "fin.gl", 82, "财务核算组", [
   ("voucher","会计凭证","doc",["voucher_id","period","amount"]),
   ("account","会计科目","master",["account_code","account_name","balance_direction"]),
   ("period","会计期间","master",["period_code","start_date","end_date"]),
   ("entry","凭证分录","doc",["entry_id","voucher_id","debit","credit"]),
   ("reconciliation","对账任务","process",["task_id","period","system_pair"]),
   ("closing","结账任务","process",["closing_id","period","org_id"]),
   ("report","财务报表","doc",["report_id","report_type","period"]),
   ("adjustment","调整单","doc",["adjustment_id","period","amount"]),
   ("exchange_rate","汇率","master",["currency_pair","rate_date","rate"]),
   ("auxiliary","辅助核算维度","master",["dimension_code","dimension_name"]),
   ("balance","科目余额","doc",["account_code","period","balance"]),
   ("accrual","预提单","doc",["accrual_id","period","amount"]),
 ]),
 ("budget", "预算成本", "budget", 82, "预算管理组", [
   ("version","预算版本","master",["version_id","fiscal_year","status"]),
   ("subject","预算科目","master",["subject_code","subject_name","control_type"]),
   ("occupation","预算占用","doc",["occupation_id","subject_code","amount"]),
   ("adjustment","预算调整单","doc",["adjustment_id","subject_code","delta"]),
   ("execution","预算执行分析","doc",["subject_code","period","executed","available"]),
   ("forecast","滚动预测","doc",["forecast_id","subject_code","period"]),
   ("cost_center","成本中心","master",["cost_center","name","owner"]),
   ("profit_center","利润中心","master",["profit_center","name"]),
   ("allocation_rule","分摊规则","master",["rule_id","basis","target"]),
   ("alert","预算预警","process",["alert_id","subject_code","threshold"]),
   ("transfer","预算调剂单","doc",["transfer_id","from_subject","to_subject","amount"]),
   ("control","预算控制规则","master",["rule_id","control_level","tolerance"]),
 ]),
 ("procurement", "采购供应", "procurement", 96, "采购共享中心", [
   ("requisition","采购申请单","doc",["requisition_id","requester","amount","category"]),
   ("order","采购订单","doc",["po_id","vendor_id","amount","delivery_date"]),
   ("vendor","供应商","master",["vendor_id","vendor_name","status"]),
   ("rfq","询价单","doc",["rfq_id","category","deadline"]),
   ("receipt","收货单","doc",["receipt_id","po_id","quantity"]),
   ("acceptance","验收单","doc",["acceptance_id","po_id","result"]),
   ("invoice_match","发票匹配","doc",["match_id","po_id","invoice_no"]),
   ("payment_request","付款申请","doc",["payment_id","po_id","amount"]),
   ("vendor_onboarding","供应商准入","process",["application_id","vendor_id","stage"]),
   ("price_list","价格库","master",["item_code","vendor_id","price"]),
   ("category","采购品类","master",["category_code","category_name"]),
   ("sourcing","寻源项目","process",["sourcing_id","category","status"]),
   ("bid","投标记录","doc",["bid_id","rfq_id","vendor_id","amount"]),
   ("framework","框架协议","doc",["agreement_id","vendor_id","valid_to"]),
 ]),
 ("contract", "合同用印", "contract", 80, "法务合同组", [
   ("contract","合同","doc",["contract_id","counterparty","amount","valid_to"]),
   ("clause","合同条款","doc",["clause_id","contract_id","clause_type"]),
   ("seal_request","用印申请","doc",["seal_id","contract_id","seal_type"]),
   ("performance","履约记录","doc",["performance_id","contract_id","milestone"]),
   ("change","合同变更","doc",["change_id","contract_id","delta_amount"]),
   ("renewal","续签任务","process",["renewal_id","contract_id","new_valid_to"]),
   ("archive","合同归档","doc",["archive_id","contract_id","storage_no"]),
   ("risk_review","合同风险审查","process",["review_id","contract_id","risk_level"]),
   ("template","合同模板","master",["template_id","template_name","scene"]),
   ("signing","电子签署","process",["signing_id","contract_id","signer"]),
 ]),
 ("hr", "人力组织", "hr", 96, "人力资源共享", [
   ("employee","员工","master",["employee_id","name","dept_id","level"]),
   ("org_unit","组织单元","master",["org_id","org_name","parent_id"]),
   ("position","岗位","master",["position_id","position_name","job_family"]),
   ("headcount","编制","master",["headcount_id","org_id","approved","used"]),
   ("movement","入转调离","process",["movement_id","employee_id","movement_type"]),
   ("attendance","考勤记录","doc",["employee_id","period","abnormal_count"]),
   ("leave","请假单","doc",["leave_id","employee_id","leave_type","days"]),
   ("performance","绩效评估","doc",["review_id","employee_id","cycle","rating"]),
   ("training","培训记录","doc",["training_id","employee_id","course"]),
   ("requisition","招聘需求","doc",["requisition_id","org_id","position_id"]),
   ("salary","薪酬档案","master",["employee_id","grade","base_salary"]),
   ("social_insurance","社保档案","master",["employee_id","city","scheme"]),
   ("labor_contract","劳动合同","doc",["contract_id","employee_id","valid_to"]),
   ("certificate","证照资质","master",["cert_id","employee_id","cert_type"]),
 ]),
 ("payroll", "薪酬发放", "payroll", 66, "薪酬福利组", [
   ("payslip","工资单","doc",["payslip_id","employee_id","period","net_pay"]),
   ("tax","个税申报","doc",["declaration_id","period","tax_amount"]),
   ("contribution","社保公积金","doc",["contribution_id","period","amount"]),
   ("bonus","奖金方案","doc",["bonus_id","org_id","period"]),
   ("disbursement","薪酬发放","process",["run_id","period","total_amount"]),
   ("bank_file","银行代发文件","doc",["file_id","period","bank"]),
   ("annual_bonus","年终奖","doc",["bonus_id","employee_id","amount"]),
   ("settlement","离职结算","doc",["settlement_id","employee_id","amount"]),
 ]),
 ("project", "项目交付", "project", 96, "项目管理办公室", [
   ("project","项目","master",["project_id","project_name","manager","status"]),
   ("wbs","工作分解","master",["wbs_id","project_id","level"]),
   ("milestone","里程碑","doc",["milestone_id","project_id","due_date"]),
   ("timesheet","工时单","doc",["timesheet_id","employee_id","project_id","hours"]),
   ("cost","项目成本","doc",["project_id","period","cost"]),
   ("change","项目变更","doc",["change_id","project_id","reason"]),
   ("closure","项目结项","process",["closure_id","project_id","result"]),
   ("resource","资源计划","doc",["project_id","role","fte"]),
   ("risk","项目风险","doc",["risk_id","project_id","level"]),
   ("deliverable","交付物","doc",["deliverable_id","project_id","version"]),
   ("master","项目主数据","master",["project_id","project_name","cost_center","budget_subject"]),
   ("evm","挣值分析","doc",["project_id","period","spi","cpi"]),
   ("acceptance","项目验收","doc",["acceptance_id","project_id","result"]),
 ]),
 ("asset", "资产设备", "asset", 72, "资产管理组", [
   ("card","资产卡片","master",["asset_id","asset_name","category","book_value"]),
   ("depreciation","折旧计划","doc",["plan_id","asset_id","period","amount"]),
   ("inventory_check","资产盘点","doc",["check_id","org_id","period"]),
   ("transfer","资产调拨","doc",["transfer_id","asset_id","to_org"]),
   ("disposal","资产报废","doc",["disposal_id","asset_id","reason"]),
   ("repair","维修工单","doc",["repair_id","asset_id","fault"]),
   ("lease","租赁合同","doc",["lease_id","asset_id","monthly_rent"]),
   ("barcode","条码标签","master",["asset_id","barcode"]),
   ("insurance","资产保险","doc",["policy_id","asset_id","coverage"]),
   ("sale","资产处置","doc",["sale_id","asset_id","price"]),
 ]),
 ("crm", "客户销售", "crm", 80, "销售运营组", [
   ("customer","客户","master",["customer_id","customer_name","level","owner"]),
   ("opportunity","商机","doc",["opportunity_id","customer_id","amount","stage"]),
   ("quote","报价单","doc",["quote_id","opportunity_id","amount"]),
   ("sales_order","销售订单","doc",["order_id","customer_id","amount"]),
   ("collection","回款单","doc",["collection_id","customer_id","amount"]),
   ("credit","信用额度","master",["customer_id","limit","used"]),
   ("contact","联系人","master",["contact_id","customer_id","role"]),
   ("ticket","服务工单","doc",["ticket_id","customer_id","severity"]),
   ("channel","渠道","master",["channel_id","channel_name","type"]),
   ("forecast","销售预测","doc",["forecast_id","period","amount"]),
 ]),
 ("it", "IT 运维", "it", 58, "IT 服务中心", [
   ("ticket","IT 工单","doc",["ticket_id","requester","category","priority"]),
   ("change","变更单","doc",["change_id","system_id","window"]),
   ("release","发布单","doc",["release_id","system_id","version"]),
   ("ci","配置项","master",["ci_id","ci_name","env"]),
   ("account","账号","doc",["account_id","employee_id","system_id"]),
   ("permission","权限申请","doc",["request_id","employee_id","role_code"]),
   ("alert","监控告警","doc",["alert_id","system_id","severity"]),
   ("kb","知识条目","master",["kb_id","title","category"]),
   ("sla","SLA 规则","master",["sla_id","priority","response_minutes"]),
   ("it_asset","IT 资产","master",["asset_id","type","assigned_to"]),
 ]),
 ("tax", "税务发票", "tax", 60, "税务管理组", [
   ("invoice","税务发票","doc",["invoice_no","amount","tax_rate","status"]),
   ("billing","开票申请","doc",["billing_id","customer_id","amount"]),
   ("verification","发票认证","doc",["verification_id","invoice_no","result"]),
   ("deduction","进项抵扣","doc",["deduction_id","period","amount"]),
   ("declaration","纳税申报","doc",["declaration_id","period","tax_type"]),
   ("tax_id","税号档案","master",["tax_id","entity_name","type"]),
   ("reversal","红冲申请","doc",["reversal_id","invoice_no","reason"]),
   ("pool","发票池","doc",["invoice_no","pool_status","owner"]),
   ("risk","税务风险","doc",["risk_id","entity_id","level"]),
   ("archive","税务归档","doc",["archive_id","period","storage_no"]),
 ]),
 ("common", "主数据与协同", "common", 44, "数据与平台组", [
   ("org_master","组织主数据","master",["org_id","org_name","erp_code"]),
   ("account_master","科目主数据","master",["account_code","account_name","erp_code"]),
   ("vendor_master","供应商主数据","master",["vendor_id","vendor_name","erp_code"]),
   ("customer_master","客户主数据","master",["customer_id","customer_name","erp_code"]),
   ("project_master","项目主数据","master",["project_id","project_name","cost_center","budget_subject"]),
   ("material_master","物料主数据","master",["material_code","material_name","uom"]),
   ("employee_master","员工主数据","master",["employee_id","name","org_id"]),
   ("cc_master","成本中心主数据","master",["cost_center","name","company_code"]),
   ("currency","币种","master",["currency_code","name","decimal"]),
   ("calendar","工作日历","master",["calendar_id","country","holiday"]),
   ("attachment","附件","doc",["attachment_id","business_id","file_type"]),
   ("approval_matrix","审批矩阵","master",["matrix_id","business_type","org_id"]),
   ("permission_matrix","权限矩阵","master",["role_code","resource","action"]),
   ("data_dict","数据字典","master",["dict_code","item_code","item_name"]),
   ("approval","审批实例","process",["approval_id","business_id","status"]),
   ("notify","消息通知","process",["message_id","receiver","channel"]),
   ("audit_log","审计日志","doc",["log_id","actor","action"]),
 ]),
]

# ---------------------------------------------------------------- 描述模板
DESC = {
 "detail": [
   "按{idf}获取{obj}的完整详情，返回{fields}及生效状态，用于流程中途补全上下文。",
   "读取{obj}的权威记录（含{fields}），供跨系统比对与回填使用。",
 ],
 "query": [
   "按条件分页查询{dom}域下的{obj}，支持{fields}过滤，返回列表与状态，用于取数与展示。",
   "检索符合条件的{obj}集合（{fields}），返回主键与关键属性，供流程筛选与关联。",
 ],
 "validate": [
   "校验{obj}是否满足{dom}域的业务规则（完整性、一致性、时效性），返回通过标记与问题清单，作为提交前闸门。",
   "对{obj}做规则体检，输出不合规项与建议处理方式，不产生写副作用。",
 ],
 "calc": [
   "按规则与参数试算{obj}相关金额或指标，返回结果与计算口径，不做任何写操作。",
 ],
 "export": [
   "导出{obj}的结构化数据（CSV/JSON），用于对账、审计与离线分析。",
 ],
 "create": [
   "创建一张{obj}，写入{fields}并登记幂等键，返回业务主键，供流程发起新事项。",
   "发起{obj}，校验必填项后落库，返回主键与初始状态。",
 ],
 "submit": [
   "提交{obj}进入审批或下游处理，返回受理状态与流水号；重复提交按幂等键返回同一结果。",
 ],
 "update": [
   "变更{obj}的指定字段（{fields}）并记录变更原因与操作人，用于跨系统回填缺失信息。",
 ],
 "cancel": [
   "作废{obj}并释放其占用的预算或资源，返回撤销结果与释放明细，通常作为失败补偿动作。",
 ],
 "archive": [
   "将{obj}连同附件与审批记录归档，生成可追溯的档案号与证据链。",
 ],
 "reconcile": [
   "核对{obj}与关联系统的数据一致性，返回差异明细与建议处理方式。",
 ],
 "notify": [
   "就{obj}相关事项向指定接收人发送通知（站内信/IM），返回消息回执。",
 ],
 "sync": [
   "从权威源同步{obj}主数据，返回同步条数、冲突清单与版本号。",
 ],
 "approve": [
   "对{obj}执行审批动作（通过/驳回/加签），需人工确认，返回审批状态与意见并全程留痕。",
 ],
 "close": [
   "关闭{obj}并结算其后续事项，返回关闭状态与需归档的材料清单。",
 ],
 "urge": [
   "对{obj}的待办人发起催办，升级提醒级别并记录催办次数。",
 ],
}

CN_VERB = {k:v[0] for k,v in ACTIONS.items()}

DOM_CN = {d[0]: d[1] for d in DOMAINS}
OWNER = {d[0]: d[3] for d in DOMAINS}

# 主线接口的业务级描述：描述质量直接决定模型能不能选对工具，模板描述只够撑数量
DESC_OVERRIDE = { "fin.expense.claim.validate": "校验报销单是否具备提交条件：逐项检查项目成本中心、预算科目、发票齐全度、差旅标准与预算余额，返回缺口清单，并标注每个缺口属于可自动补、需审批还是需本人补件。",
 "fin.expense.claim.detail": "按报销单号获取详情：金额、关联出差申请、项目、成本中心、当前状态与发票张数，用于流程中途核对上下文。",
 "fin.expense.claim.submit": "提交报销单进入财务复核：前置条件（成本中心、审批通过、预算充足）不满足时拒绝并返回原因；通过则生成凭证。幂等，重复提交返回同一流水号。",
 "fin.expense.claim.archive": "将已完成的报销单连同发票影像与审批记录归档，生成档案号与可审计的证据链。",
 "fin.expense.claim.cancel": "作废报销单并释放其占用的预算额度，返回释放明细；用于审批驳回或流程失败后的补偿。",
 "fin.expense.invoice.query": "查询某张报销单下的发票池：返回已挂接发票明细（类型、金额、开票方、开票日期）与缺失类型清单，用于识别缺票。",
 "fin.expense.policy.validate": "按员工职级、出差城市与费用类型校验差旅标准：返回住宿、交通、补助的限额与实际金额对比，标记超标项。",
 "common.project_master.detail": "按项目号获取项目主数据：项目名称、负责人、所属成本中心、预算科目与生效状态。费控本地缺字段时以 ERP-B 为权威源读取，返回中标注 authority。",
 "common.project_master.update": "回填项目的成本中心与预算科目：写入费控本地主数据并记录变更原因与操作人；跨系统回填属于跨部门变更，需先取得审批。",
 "common.project_master.query": "按项目名称或负责人检索项目主数据列表，返回项目号、成本中心、预算科目与状态。",
 "common.cc_master.detail": "按成本中心编码获取详情：名称、所属公司代码、负责人与生效状态。",
 "common.approval.create": "发起跨部门审批实例：指定业务对象与审批链（如项目经理→财务BP），返回审批实例号与待办人；同一业务对象重复发起按幂等返回已有实例。",
 "common.approval.query": "查询审批实例当前状态：返回待办人、已等待时长、各节点状态与审批意见；状态为 pending 表示仍需人工处理，approved 才可继续。",
 "common.approval.urge": "对审批实例的当前待办人催办：level=1 催办当前节点，level=2 升级至上级审批人；返回催办对象与级别。",
 "common.approval.cancel": "撤销审批实例并通知各节点，用于流程终止或业务取消后的清理。",
 "common.notify.create": "向指定接收人发送业务通知（IM/站内信）：返回消息回执；用于告知申请人补件、审批结果或流程进展。",
 "budget.execution.detail": "按预算科目与期间查询预算执行情况：返回预算总额、已执行金额、可用余额与控制级别，用于判断这笔支出能否占用。",
 "budget.occupation.detail": "按占用单号查询预算占用明细：占用金额、占用状态、关联业务单据与释放情况。",
 "budget.transfer.create": "发起预算调剂：从源科目调出、调入目标科目，返回调剂单号；用于预算不足时的合规调整。",
 "hr.employee.detail": "按员工号获取员工信息：姓名、部门、职级、组织与常用成本中心，用于差旅标准匹配与审批链解析。",
}

# 主线写接口的参数字段：契约里不写清字段，模型就只能瞎猜参数
PARAM_OVERRIDE = {
 "fin.expense.claim.update": {
   "cost_center": "成本中心编码，值来自项目主数据权威源",
   "budget_subject": "预算科目编码，值来自项目主数据权威源"},
 "common.project_master.update": {
   "cost_center": "要写入的成本中心编码",
   "budget_subject": "要写入的预算科目编码"},
 "common.approval.create": {
   "business_type": "审批事项类型，如'项目成本归属变更'"},
 "common.notify.create": {
   "to": "接收人（员工号或群 ID）",
   "content": "通知正文，说明要对方做什么"},
}

def build():
    tools = []
    # 主线必需的接口：不因配额截断而丢失
    for dkey, dcn, prefix, quota, owner, objs in DOMAINS:
        cands = []
        for (oen, ocn, kind, fields) in objs:
            for act in BY_KIND[kind]:
                acn, risk = ACTIONS[act]
                tid = f"{prefix}.{oen}.{act}"
                idf = fields[0]
                fdesc = "、".join(fields[1:4])
                variants = DESC[act]
                desc = variants[(len(cands) % len(variants))].format(
                    obj=ocn, dom=dcn, idf=idf, fields=fdesc)
                params = {"type": "object", "properties": {}}
                params["properties"][idf] = {"type": "string", "desc": f"{ocn}主键"}
                extra = [f for f in fields[1:] if f not in ("employee_id",)][:2]
                for f in extra:
                    params["properties"][f] = {"type": "string", "desc": f"{f}，可留空按上下文推断"}
                if risk != "read":
                    params["properties"]["reason"] = {"type": "string", "desc": "操作原因，写操作必填"}
                for k, v in PARAM_OVERRIDE.get(tid, {}).items():
                    params["properties"][k] = {"type": "string", "desc": v}
                params["required"] = [idf]
                ret = {
                    "read": {"ok": True, "data": "对象或列表", "source": "系统标识"},
                    "write": {"ok": True, "id": f"{oen}_id", "status": "受理状态"},
                    "approve": {"ok": True, "approval_id": "审批实例号", "status": "pending|approved|rejected"},
                }[risk]
                compensation = None
                if risk == "write":
                    compensation = f"调用 {prefix}.{oen}.cancel 或人工回滚并留痕"
                elif risk == "approve":
                    compensation = "审批不可自动回滚，需走人工复核与撤销流程"
                cands.append({
                    "id": tid,
                    "name": f"{oen}_{act}",
                    "domain": dkey,
                    "domain_cn": dcn,
                    "object": ocn,
                    "object_key": oen,
                    "action": act,
                    "action_cn": acn,
                    "title": f"{acn}{ocn}",
                    "desc": DESC_OVERRIDE.get(tid, desc),
                    "method": "GET" if risk == "read" and act in ("detail", "query", "export") else "POST",
                    "path": "/" + tid.replace(".", "/"),
                    "risk": risk,
                    "needs_human": risk == "approve",
                    "idempotent": risk == "read" or act in ("create", "submit", "cancel", "sync"),
                    "scopes": [f"{dkey}:{'read' if risk=='read' else 'write'}"],
                    "params": params,
                    "returns": ret,
                    "compensation": compensation,
                    "sla_ms": 80 + (int(hashlib.md5(tid.encode()).hexdigest(), 16) % 420),
                    "owner": owner,
                    "version": "v1",
                })
        # 主线接口前置：保证不被配额截断
        ordered = [c for c in cands if c["id"] in ESSENTIAL] + [c for c in cands if c["id"] not in ESSENTIAL]
        if len(ordered) < quota:
            raise SystemExit(f"域 {dkey} 只有 {len(ordered)} 个候选，不够配额 {quota}")
        tools.extend(ordered[:quota])
    return tools

if __name__ == "__main__":
    tools = build()
    assert len(tools) == 1000, f"期望 1000，实际 {len(tools)}"
    assert len({t["id"] for t in tools}) == 1000, "存在重复 id"

    with open(os.path.join(BASE, "catalog.json"), "w", encoding="utf-8") as f:
        json.dump(tools, f, ensure_ascii=False, indent=1)

    with open(os.path.join(BASE, "catalog.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id","业务域","对象","动作","风险","方法","路径","是否需要人工","幂等","权限域","补偿动作","SLA(ms)","负责人","描述"])
        for t in tools:
            w.writerow([t["id"], t["domain_cn"], t["object"], t["action_cn"], t["risk"], t["method"],
                        t["path"], "是" if t["needs_human"] else "否", "是" if t["idempotent"] else "否",
                        ",".join(t["scopes"]), t["compensation"] or "-", t["sla_ms"], t["owner"], t["desc"]])

    from collections import Counter
    stats = {
        "total": len(tools),
        "domains": len(DOMAINS),
        "by_domain": dict(Counter(t["domain_cn"] for t in tools)),
        "by_risk": dict(Counter(t["risk"] for t in tools)),
        "by_action": dict(Counter(t["action_cn"] for t in tools)),
        "human_required": sum(1 for t in tools if t["needs_human"]),
        "idempotent": sum(1 for t in tools if t["idempotent"]),
        "avg_sla": round(sum(t["sla_ms"] for t in tools)/len(tools)),
    }
    with open(os.path.join(BASE, "catalog_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
