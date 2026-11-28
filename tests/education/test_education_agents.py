import pytest

from rkjo_education.agents import register_education_agents
from rkjo_education.course.membership import CourseAccess, CourseMembership, CourseMemberRole
from rkjo_education.course.models import Course
from rkjo_education.course.service import CourseService
from rkjo_kernel.harness import AgentCatalog, AgentRunner, InMemoryHarnessStateStore
from rkjo_kernel.mission.execution_context import ExecutionContext

from tests.kernel.harness._scripted_llm import ScriptedLLM, call


class Repo:
    def __init__(self):
        self.items = {}

    def get(self, *, tenant_id, course_id):
        return self.items.get((tenant_id, course_id))

    def save(self, course):
        self.items[(course.tenant_id, course.course_id)] = course

    def list_for_tenant(self, tenant_id):
        return [c for (t, _), c in self.items.items() if t == tenant_id]


class Members:
    def __init__(self, members):
        self.members = members

    def get(self, *, tenant_id, course_id, subject):
        return self.members.get((tenant_id, course_id, subject))


def runner_for(turns, members):
    service = CourseService(Repo())
    service.create(Course(course_id="maths-6", tenant_id="t1", title="Fractions", subject="maths", level="6e"))
    catalog = AgentCatalog()
    register_education_agents(catalog, course_service=service, course_access=CourseAccess(Members(members)))
    llm = ScriptedLLM(turns)
    return AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), catalog=catalog), llm


def test_tutor_reads_course_for_member():
    members = {("t1", "maths-6", "alice"): CourseMembership(
        tenant_id="t1", course_id="maths-6", subject="alice", role=CourseMemberRole.LEARNER)}
    runner, llm = runner_for([[call("get_course", "c1", course_id="maths-6")], "On parle de fractions."], members)
    result = runner.run("education_tutor", "Aide-moi", context=ExecutionContext(mission_id="m", tenant_id="t1", user_id="alice"))
    assert result.status == "completed"
    assert result.tool_calls[0]["ok"] and "Fractions" in result.tool_calls[0]["output_preview"]


def test_tutor_refuses_course_without_membership():
    runner, llm = runner_for([[call("get_course", "c1", course_id="maths-6")], "Accès refusé."], {})
    result = runner.run("education_tutor", "Aide-moi", context=ExecutionContext(mission_id="m", tenant_id="t1", user_id="mallory"))
    assert result.status == "completed"
    assert result.tool_calls[0]["ok"] is False
    assert "membership" in result.tool_calls[0]["error"].lower()
