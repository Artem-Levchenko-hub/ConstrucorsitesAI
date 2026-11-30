from yleum_api.models.generation_run import GenerationRun

INSTALL_MODE = "template:booking:v1"
INSTALL_MARKER = "curated_booking_install_v1"
INSTALL_PROMPT = "Установить шаблон «Онлайн-запись»"


def trusted_booking_install(run: GenerationRun) -> bool:
    state = getattr(run, "agent_state", None)
    return (
        isinstance(state, dict)
        and state.get(INSTALL_MARKER) is True
        and (run.idempotency_key == INSTALL_MODE and run.response_mode == "build")
    )
