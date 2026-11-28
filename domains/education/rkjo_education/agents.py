"""Education agents for the RKJO tool-calling harness."""

from __future__ import annotations

from typing import Any

from rkjo_education.course.membership import CourseAccess, CourseMemberRole
from rkjo_education.course.service import CourseService
from rkjo_kernel.harness.agent_loop import AgentSpec
from rkjo_kernel.harness.builtin_tools import calculator, search_documents_tool
from rkjo_kernel.harness.function_tools import FunctionTool
from rkjo_kernel.harness.runner import AgentCatalog
from rkjo_kernel.tools.context import ToolExecutionContext

TUTOR_INSTRUCTIONS = (
    "Tu es un tuteur pédagogique RKJO. Tu aides l'apprenant à comprendre, sans faire le travail à sa place : "
    "explique pas à pas, pose une question de vérification, adapte-toi au niveau du cours. "
    "Avant de répondre sur un cours, consulte-le avec get_course. Appuie-toi sur les documents du cours "
    "quand c'est possible et cite les sources [n]. Réponds en français."
)


def _identity(context: ToolExecutionContext | None) -> tuple[str, str | None]:
    execution = context.metadata.get("execution_context") if context is not None else None
    tenant_id = getattr(execution, "tenant_id", None)
    if not tenant_id:
        raise PermissionError("Tenant-bound context required.")
    return tenant_id, getattr(execution, "user_id", None)


def course_tools(course_service: CourseService, course_access: CourseAccess | None) -> list[FunctionTool]:
    def get_course(course_id: str, context: ToolExecutionContext | None = None) -> dict[str, Any]:
        """Donne le titre, la matière, le niveau et les documents d'un cours auquel l'apprenant a accès."""
        tenant_id, subject = _identity(context)
        if course_access is not None:
            course_access.require(
                tenant_id=tenant_id, course_id=course_id, subject=subject,
                allowed_roles=tuple(CourseMemberRole),
            )
        course = course_service.get(tenant_id=tenant_id, course_id=course_id)
        return {
            "course_id": course.course_id,
            "title": course.title,
            "subject": course.subject,
            "level": course.level,
            "curriculum_id": course.curriculum_id,
            "document_ids": list(course.document_ids),
        }

    return [FunctionTool.from_callable(get_course, tags=("education",))]


def register_education_agents(
    catalog: AgentCatalog,
    *,
    course_service: CourseService,
    course_access: CourseAccess | None = None,
    search_service: Any | None = None,
) -> AgentSpec:
    tools: list[FunctionTool] = [*course_tools(course_service, course_access), calculator]
    if search_service is not None:
        tools.append(search_documents_tool(search_service))
    tutor = AgentSpec(
        name="education_tutor",
        description="Tuteur pédagogique qui s'appuie sur les cours et documents du tenant.",
        instructions=TUTOR_INSTRUCTIONS,
        tools=tuple(tools),
        max_steps=10,
    )
    catalog.register(tutor, replace_existing=True)
    return tutor


def catalog_hook(catalog: AgentCatalog, *, database_url: str, search_service: Any | None = None) -> None:
    """Hook for ``rkjo_kernel.harness.factory`` (``RKJO_AGENT_DOMAINS=education``)."""
    from rkjo_education.course.membership import PostgresCourseMembershipRepository
    from rkjo_education.course.postgres_repository import PostgresCourseRepository

    memberships = PostgresCourseMembershipRepository(database_url)
    memberships.initialize_schema()
    register_education_agents(
        catalog,
        course_service=CourseService(PostgresCourseRepository(database_url)),
        course_access=CourseAccess(memberships),
        search_service=search_service,
    )
