#!/usr/bin/env python3
"""stage-form-file-inputs 실제 화면 시험(tests/live/stage_form_file_ui.mjs) · 데모용 시험 정의(시험 테넌트 oqtfix 전용, 지어낸 회사 가나정밀).

  python3 tests/live/stage_form_file_ui_fixture.py sql   > def.sql      # 넣기(에이전트 프로필 · 정의 · 폼 2 · 정의 체계도 항목)
  python3 tests/live/stage_form_file_ui_fixture.py clean > clean.sql    # 지우기(이 정의 · 인스턴스 · 할 일 · 프로필 · 체계도 항목만)
  python3 tests/live/stage_form_file_ui_fixture.py xlsx <경로>          # 시연 엑셀(가나정밀 부서별 충원 요청서)

에이전트 단계의 orchestration 은 시험용 실행기 이름(`deepagents-sff`)이다 — 같은 DB 를 쓰는 공용 deepagents(옛 코드, 폴링 켬)가
이 할 일을 집어 가지 않고, 이 가지 코드로 띄운 시험 인스턴스(server.AGENT_TYPE 만 바꿔 띄움)가 집게 하려고.
"""
import json
import sys
from xml.sax.saxutils import escape

TENANT = "oqtfix"
PID = "sff-staffing-review"
PNAME = "충원 요청 검토"
HUMAN = "f4e65d7a-6f95-49be-a654-ae7899b2a256"  # 시험관리자(oqtfix)
AGENT = "b7d1f0c2-5a4e-4c1d-9e3b-2f18c0a51218"  # 이 데모가 만드는 에이전트 프로필
ORCH = "deepagents-sff"
R_HUMAN, R_AGENT = "인사 담당자", "충원 요청 검토 에이전트"
F1, F2 = f"{PID}_receive_request_form", f"{PID}_review_request_form"

DESC1 = "인사 담당자가 부서별 충원 요청서(엑셀)를 첨부해 접수한다."
INST1 = "부서별 충원 요청서(엑셀)를 파일 칸에 첨부하고 접수일과 비고를 적어 접수합니다."
DESC2 = "충원 요청 검토 에이전트가 첨부된 부서별 충원 요청서(엑셀)를 열어 줄마다 확인한다."
INST2 = ("첨부된 부서별 충원 요청서(엑셀)를 열어 줄마다 증감(요청 인원 − 현 인원)이 맞는지, 사유가 비어 있지 않은지 확인합니다. "
         "부서별 검토 요약과 증감 합계를 적고, 확인이 필요한 줄은 줄번호와 까닭을 함께 적습니다.")

FORM1 = f"""<section>
  <row-layout name="request_receive_layout" alias="충원 요청 접수" is_multidata_mode="false" v-model="formValues" v-slot="slotProps"><div class="row">
    <div class="col-sm-6">
      <file-field name="request_file" alias="부서별 충원 요청서(엑셀)" disabled="false" readonly="false" v-model="slotProps.modelValue['request_file']"></file-field>
    </div>
    <div class="col-sm-6">
      <text-field name="receive_date" alias="접수일" type="date" disabled="false" readonly="false" v-model="slotProps.modelValue['receive_date']"></text-field>
    </div>
  </div></row-layout>
</section>
<section>
  <row-layout name="request_remarks_layout" alias="접수 비고" is_multidata_mode="false" v-model="formValues" v-slot="slotProps"><div class="row">
    <div class="col-sm-12">
      <textarea-field name="receive_remarks" alias="접수 비고" rows="3" disabled="false" readonly="false" v-model="slotProps.modelValue['receive_remarks']"></textarea-field>
    </div>
  </div></row-layout>
</section>"""
FIELDS1 = [
    {"key": "request_file", "text": "부서별 충원 요청서(엑셀)", "type": "file", "disabled": "false", "readonly": "false"},
    {"key": "receive_date", "text": "접수일", "type": "date", "disabled": "false", "readonly": "false"},
    {"key": "receive_remarks", "text": "접수 비고", "type": "textarea", "disabled": "false", "readonly": "false"},
]
FORM2 = f"""<section>
  <row-layout name="review_total_layout" alias="검토 결과" is_multidata_mode="false" v-model="formValues" v-slot="slotProps"><div class="row">
    <div class="col-sm-6">
      <text-field name="total_rows" alias="확인한 줄 수" type="number" disabled="false" readonly="false" v-model="slotProps.modelValue['total_rows']"></text-field>
    </div>
    <div class="col-sm-6">
      <text-field name="total_delta" alias="증감 합계(명)" type="number" disabled="false" readonly="false" v-model="slotProps.modelValue['total_delta']"></text-field>
    </div>
  </div></row-layout>
</section>
<section>
  <row-layout name="review_rows_layout" alias="줄별 검토" is_multidata_mode="false" v-model="formValues" v-slot="slotProps"><div class="row">
    <div class="col-sm-6">
      <textarea-field name="review_summary" alias="부서별 검토 요약" rows="6" disabled="false" readonly="false" v-model="slotProps.modelValue['review_summary']"></textarea-field>
    </div>
    <div class="col-sm-6">
      <textarea-field name="check_rows" alias="확인이 필요한 줄(줄번호 · 까닭)" rows="6" disabled="false" readonly="false" v-model="slotProps.modelValue['check_rows']"></textarea-field>
    </div>
  </div></row-layout>
</section>"""
FIELDS2 = [
    {"key": "total_rows", "text": "확인한 줄 수", "type": "number", "disabled": "false", "readonly": "false"},
    {"key": "total_delta", "text": "증감 합계(명)", "type": "number", "disabled": "false", "readonly": "false"},
    {"key": "review_summary", "text": "부서별 검토 요약", "type": "textarea", "disabled": "false", "readonly": "false"},
    {"key": "check_rows", "text": "확인이 필요한 줄(줄번호 · 까닭)", "type": "textarea", "disabled": "false", "readonly": "false"},
]
INPUTS = [f"{F1}.request_file", f"{F1}.receive_date", f"{F1}.receive_remarks"]


def definition():
    ev = lambda i, n, t, role: {"id": i, "name": n, "role": role, "type": t, "srcTrg": None, "process": "Process_1",
                                "condition": {}, "properties": "{}", "description": n}
    a1 = {"id": "receive_request", "name": "충원 요청 접수", "role": R_HUMAN, "tool": f"formHandler:{F1}", "type": "userTask",
          "agent": None, "tools": [], "skills": [], "process": PID, "duration": 3, "agentMode": "none", "inputData": [],
          "rootAgent": None, "outputData": ["부서별 충원 요청서(엑셀)"], "properties": "{}", "agentConfig": None, "attachments": [],
          "checkpoints": ["엑셀 파일이 첨부됐는가"], "description": DESC1, "instruction": INST1, "orchestration": None,
          "attachedEvents": None, "usePresetAgent": False, "customProperties": [], "agentAssignedFrom": None}
    a2 = {"id": "review_request", "name": "충원 요청 검토", "role": R_AGENT, "tool": f"formHandler:{F2}", "type": "userTask",
          "agent": AGENT, "tools": [], "skills": [], "process": PID, "duration": 1, "menuName": "", "agentMode": "complete",
          "inputData": INPUTS, "rootAgent": None, "outputData": ["충원 요청 검토 결과"], "properties": "{}", "systemName": "",
          "agentConfig": None, "attachments": [], "checkpoints": ["모든 줄을 확인했는가", "확인이 필요한 줄에 줄번호와 까닭을 적었는가"],
          "description": DESC2, "instruction": INST2, "manualLinks": [], "orchestration": ORCH, "attachedEvents": None,
          "usePresetAgent": True, "customProperties": [], "agentAssignedFrom": "manual"}
    return {
        "data": [{"name": "부서별 충원 요청서(엑셀)", "type": "Attachment", "description": "부서마다 현 인원과 요청 인원을 적은 엑셀"},
                 {"name": "충원 요청 검토 결과", "type": "Form", "description": "줄별 확인 결과와 증감 합계"}],
        "roles": [{"name": R_HUMAN, "default": [HUMAN], "endpoint": [HUMAN], "resolutionRule": "충원 요청을 접수하는 인사 담당자"},
                  {"name": R_AGENT, "default": [AGENT], "endpoint": [AGENT], "resolutionRule": "자동화 에이전트"}],
        "events": [ev("start_event", "충원 요청 검토 시작", "startEvent", R_HUMAN), ev("end_event", "충원 요청 검토 완료", "endEvent", R_AGENT)],
        "gateways": [ev("start_event", "충원 요청 검토 시작", "startEvent", R_HUMAN), ev("end_event", "충원 요청 검토 완료", "endEvent", R_AGENT)],
        "sequences": [
            {"id": "SequenceFlow_start_event_receive_request", "source": "start_event", "target": "receive_request", "condition": "", "properties": "{}"},
            {"id": "SequenceFlow_receive_request_review_request", "source": "receive_request", "target": "review_request", "condition": "", "properties": "{}"},
            {"id": "SequenceFlow_review_request_end_event", "source": "review_request", "target": "end_event", "condition": "", "properties": "{}"},
        ],
        "activities": [a1, a2],
        "version": "0.1", "formDrafts": [], "description": "", "version_tag": "minor",
        "participants": {"id": "Participant", "name": PNAME, "processRef": "Process_1"},
        "subProcesses": [], "shortDescription": {"text": None}, "instanceNamePattern": None,
        "processDefinitionId": PID, "processDefinitionName": PNAME, "isHorizontal": True,
    }


def attr(obj):
    return escape(json.dumps(obj, ensure_ascii=False), {'"': "&#34;"})


def bpmn():
    t1 = {"description": DESC1, "instruction": INST1, "role": R_HUMAN, "agentMode": "none", "orchestration": None,
          "inputData": [], "tool": f"formHandler:{F1}", "outputData": ["부서별 충원 요청서(엑셀)"], "checkpoints": ["엑셀 파일이 첨부됐는가"]}
    t2 = {"role": R_AGENT, "duration": None, "instruction": INST2, "description": DESC2,
          "checkpoints": ["모든 줄을 확인했는가", "확인이 필요한 줄에 줄번호와 까닭을 적었는가"], "agent": AGENT, "rootAgent": None,
          "usePresetAgent": True, "agentMode": "complete", "orchestration": ORCH, "agentConfig": None, "agentAssignedFrom": "manual",
          "attachments": [], "inputData": INPUTS, "tool": f"formHandler:{F2}", "customProperties": [], "manualLinks": [],
          "systemName": "", "menuName": "", "tools": [], "skills": [],
          "eventSynchronization": {"eventType": "", "attributes": [], "mappingContext": {"mappingElements": []}},
          "mapperIn": {"mappingElements": []}, "comments": []}
    lane = lambda e: attr({"roleResolutionContext": {"endpoint": [e], "_type": "org.uengine.kernel.DirectRoleResolutionContext"}})
    var = lambda d: attr({"value": "", "options": {"description": d}})
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:uengine="http://uengine" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Definitions_{PID}" name="{PNAME}" targetNamespace="http://bpmn.io/schema/bpmn" exporter="Custom BPMN Modeler" exporterVersion="1.0">
  <bpmn:collaboration id="Collaboration_1">
    <bpmn:participant id="Participant" name="{PNAME}" processRef="Process_1" />
  </bpmn:collaboration>
  <bpmn:process id="Process_1" name="{PNAME}" isExecutable="true" megaProcessId="미분류" majorProcessId="미분류">
    <bpmn:extensionElements>
      <uengine:properties json="{attr({"definitionName": PNAME, "version": "0.1", "shortDescription": {"text": None}})}">
        <uengine:variable json="{var("부서마다 현 인원과 요청 인원을 적은 엑셀")}" name="부서별 충원 요청서(엑셀)" type="attachment" />
        <uengine:variable json="{var("줄별 확인 결과와 증감 합계")}" name="충원 요청 검토 결과" type="form" />
      </uengine:properties>
    </bpmn:extensionElements>
    <bpmn:laneSet id="LaneSet_1">
      <bpmn:lane id="Lane_0" name="{R_HUMAN}" resolutionRule="충원 요청을 접수하는 인사 담당자">
        <bpmn:extensionElements>
          <uengine:properties json="{lane(HUMAN)}" />
        </bpmn:extensionElements>
        <bpmn:flowNodeRef>start_event</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>receive_request</bpmn:flowNodeRef>
      </bpmn:lane>
      <bpmn:lane id="Lane_1" name="{R_AGENT}" resolutionRule="자동화 에이전트">
        <bpmn:extensionElements>
          <uengine:properties json="{lane(AGENT)}" />
        </bpmn:extensionElements>
        <bpmn:flowNodeRef>review_request</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>end_event</bpmn:flowNodeRef>
      </bpmn:lane>
    </bpmn:laneSet>
    <bpmn:sequenceFlow id="SequenceFlow_start_event_receive_request" sourceRef="start_event" targetRef="receive_request" />
    <bpmn:sequenceFlow id="SequenceFlow_receive_request_review_request" sourceRef="receive_request" targetRef="review_request" />
    <bpmn:sequenceFlow id="SequenceFlow_review_request_end_event" sourceRef="review_request" targetRef="end_event" />
    <bpmn:startEvent id="start_event" name="충원 요청 검토 시작">
      <bpmn:extensionElements>
        <uengine:properties json="{attr({"description": "충원 요청서 접수로 시작", "role": R_HUMAN})}" />
      </bpmn:extensionElements>
      <bpmn:outgoing>SequenceFlow_start_event_receive_request</bpmn:outgoing>
    </bpmn:startEvent>
    <bpmn:endEvent id="end_event" name="충원 요청 검토 완료">
      <bpmn:extensionElements>
        <uengine:properties json="{attr({"description": "검토 결과 기록으로 종료", "role": R_AGENT})}" />
      </bpmn:extensionElements>
      <bpmn:incoming>SequenceFlow_review_request_end_event</bpmn:incoming>
    </bpmn:endEvent>
    <bpmn:userTask id="receive_request" name="충원 요청 접수">
      <bpmn:extensionElements>
        <uengine:properties json="{attr(t1)}" />
      </bpmn:extensionElements>
      <bpmn:incoming>SequenceFlow_start_event_receive_request</bpmn:incoming>
      <bpmn:outgoing>SequenceFlow_receive_request_review_request</bpmn:outgoing>
    </bpmn:userTask>
    <bpmn:userTask id="review_request" name="충원 요청 검토">
      <bpmn:extensionElements>
        <uengine:properties json="{attr(t2)}" />
      </bpmn:extensionElements>
      <bpmn:incoming>SequenceFlow_receive_request_review_request</bpmn:incoming>
      <bpmn:outgoing>SequenceFlow_review_request_end_event</bpmn:outgoing>
    </bpmn:userTask>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="BPMNDiagram_1">
    <bpmndi:BPMNPlane id="BPMNPlane_1" bpmnElement="Collaboration_1">
      <bpmndi:BPMNShape id="Participant_1" bpmnElement="Participant" isHorizontal="true">
        <dc:Bounds x="-50" y="0" width="650" height="240" />
        <bpmndi:BPMNLabel />
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="BPMNShape_1" bpmnElement="Lane_1" isHorizontal="true">
        <dc:Bounds x="-20" y="120" width="620" height="120" />
        <bpmndi:BPMNLabel />
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="BPMNShape_0" bpmnElement="Lane_0" isHorizontal="true">
        <dc:Bounds x="-20" y="0" width="620" height="120" />
        <bpmndi:BPMNLabel />
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_start_event" bpmnElement="start_event">
        <dc:Bounds x="60" y="43" width="34" height="34" />
        <bpmndi:BPMNLabel>
          <dc:Bounds x="40" y="82" width="74" height="14" />
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="BPMNShape_receive_request" bpmnElement="receive_request">
        <dc:Bounds x="154" y="20" width="100" height="80" />
        <bpmndi:BPMNLabel>
          <dc:Bounds x="154" y="105" width="100" height="14" />
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="BPMNShape_review_request" bpmnElement="review_request">
        <dc:Bounds x="324" y="140" width="100" height="80" />
        <bpmndi:BPMNLabel>
          <dc:Bounds x="324" y="225" width="100" height="14" />
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_end_event" bpmnElement="end_event">
        <dc:Bounds x="504" y="163" width="34" height="34" />
        <bpmndi:BPMNLabel>
          <dc:Bounds x="484" y="202" width="74" height="14" />
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="BPMNEdge_start_event_receive_request" bpmnElement="SequenceFlow_start_event_receive_request">
        <di:waypoint x="94" y="60" />
        <di:waypoint x="154" y="60" />
      </bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="BPMNEdge_receive_request_review_request" bpmnElement="SequenceFlow_receive_request_review_request">
        <di:waypoint x="254" y="60" />
        <di:waypoint x="289" y="60" />
        <di:waypoint x="289" y="180" />
        <di:waypoint x="324" y="180" />
      </bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="BPMNEdge_review_request_end_event" bpmnElement="SequenceFlow_review_request_end_event">
        <di:waypoint x="424" y="180" />
        <di:waypoint x="504" y="180" />
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>
"""


def lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def sql():
    agent_goal = "부서별 충원 요청서의 모든 줄을 열어 증감 계산과 사유 기재를 확인하고, 확인이 필요한 줄을 줄번호와 까닭으로 정리한다."
    agent_persona = "가나정밀 인사팀의 검토 담당 에이전트. 숫자를 하나씩 대조하고, 결과는 짧고 분명한 존댓말로 적는다."
    out = ["begin;"]
    out.append(
        "insert into public.users (id, username, profile, email, is_admin, role, tenant_id, goal, persona, tools, is_agent, agent_type, is_draft, permission_ids, membership_status) values "
        f"({lit(AGENT)}, {lit(R_AGENT)}, '/images/chat-icon.png', null, false, {lit('첨부된 충원 요청서를 열어 줄마다 확인한다.')}, {lit(TENANT)}, {lit(agent_goal)}, {lit(agent_persona)}, '', true, 'agent', false, '{{}}', 'approved');")
    out.append(
        "insert into proc_def (id, name, definition, bpmn, tenant_id, isdeleted, type, is_draft) values "
        f"({lit(PID)}, {lit(PNAME)}, {lit(json.dumps(definition(), ensure_ascii=False))}::jsonb, {lit(bpmn())}, {lit(TENANT)}, false, 'bpmn', false);")
    for fid, act, html, fields in ((F1, "receive_request", FORM1, FIELDS1), (F2, "review_request", FORM2, FIELDS2)):
        out.append(
            "insert into form_def (id, html, proc_def_id, activity_id, tenant_id, fields_json) values "
            f"({lit(fid)}, {lit(html)}, {lit(PID)}, {lit(act)}, {lit(TENANT)}, {lit(json.dumps(fields, ensure_ascii=False))}::jsonb);")
    # 정의 체계도(미분류)에 항목 하나 — 이미 있으면 그대로
    out.append(f"""update configuration set value = jsonb_set(value, '{{mega_proc_list,0,major_proc_list,0,sub_proc_list}}',
  (value #> '{{mega_proc_list,0,major_proc_list,0,sub_proc_list}}') || {lit(json.dumps([{"id": PID, "name": PNAME, "path": PID}], ensure_ascii=False))}::jsonb)
  where key='proc_map' and tenant_id={lit(TENANT)} and not (value::text like {lit('%' + PID + '%')});""")
    out.append("commit;")
    return "\n".join(out)


def clean():
    like = lit(PID + "%")
    return "\n".join([
        "begin;",
        f"delete from events where proc_inst_id like {like};",
        f"delete from proc_inst_source where proc_inst_id like {like};",
        f"delete from todolist where tenant_id={lit(TENANT)} and (proc_def_id={lit(PID)} or proc_inst_id like {like});",
        f"delete from bpm_proc_inst where tenant_id={lit(TENANT)} and (proc_def_id={lit(PID)} or proc_inst_id like {like});",
        f"delete from form_def where tenant_id={lit(TENANT)} and proc_def_id={lit(PID)};",
        f"delete from proc_def where tenant_id={lit(TENANT)} and id={lit(PID)};",
        f"delete from public.users where id={lit(AGENT)} and tenant_id={lit(TENANT)};",
        f"""update configuration set value = jsonb_set(value, '{{mega_proc_list,0,major_proc_list,0,sub_proc_list}}',
  coalesce((select jsonb_agg(e) from jsonb_array_elements(value #> '{{mega_proc_list,0,major_proc_list,0,sub_proc_list}}') e where e->>'id' <> {lit(PID)}), '[]'::jsonb))
  where key='proc_map' and tenant_id={lit(TENANT)};""",
        "commit;",
    ])


def xlsx(path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "충원 요청"
    head = ["줄", "부서코드", "부서명", "직무", "직급", "현 인원", "요청 인원", "증감", "사유"]
    rows = [
        [1, "D110", "생산1팀", "가공 기능직", "사원", 24, 27, 3, "신규 가공 라인 가동"],
        [2, "D120", "생산2팀", "조립 기능직", "사원", 18, 20, 2, "주문 증가에 따른 2교대 운영"],
        [3, "D210", "품질보증팀", "품질 검사원", "주임", 6, 7, 1, "출하 검사 강화"],
        [4, "D310", "설비보전팀", "설비 보전원", "대리", 5, 7, 2, "노후 설비 교체 대응"],
        [5, "D410", "구매팀", "구매 담당", "사원", 4, 5, 1, ""],
    ]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDE7F5")
    for r in rows:
        ws.append(r)
    ws.append(["합계", "", "", "", "", 57, 66, 9, ""])
    for col, w in zip("ABCDEFGHI", (6, 10, 12, 14, 8, 9, 10, 8, 30)):
        ws.column_dimensions[col].width = w
    wb.save(path)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "sql":
        print(sql())
    elif cmd == "clean":
        print(clean())
    elif cmd == "xlsx":
        xlsx(sys.argv[2])
    elif cmd == "bpmn":
        print(bpmn())
