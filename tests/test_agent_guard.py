from jobarr import agent_guard


def test_tailor_rules_deny_data_home_and_secrets():
    for d in ("data", "home", "config", "logs", "secrets", "proc", "etc", "adapters"):
        assert f"Read(//{d}/**)" in agent_guard.TAILOR_READ_DENY


def test_resume_rules_are_the_tailoring_rules():
    # the resume Claude runs in <repo>/out/resume-drafts/<id>, so it needs none of /data
    assert agent_guard.RESUME_READ_DENY == agent_guard.TAILOR_READ_DENY
    assert "Read(//data/**)" in agent_guard.RESUME_READ_DENY


def test_guard_drops_all_three_prefixes():
    out = agent_guard.agent_env({"JOBARR_SECRET": "a", "JOBHUB_SECRET": "b", "JOBWATCH_WEBHOOK": "c",
                                 "PATH": "/bin"})
    assert out == {"PATH": "/bin"}


def test_agent_env_drops_jobhub_and_jobwatch_values():
    env = agent_guard.agent_env({"JOBHUB_PRIVATE_WEBHOOK": "w", "JOBWATCH_WEBHOOK": "x",
                                 "JOBHUB_PASSWORD": "p", "HOME": "/home/claude", "PATH": "/bin",
                                 "TZ": "UTC", "CLAUDE_CODE_OAUTH_TOKEN": "t"})
    assert env == {"HOME": "/home/claude", "PATH": "/bin", "TZ": "UTC", "CLAUDE_CODE_OAUTH_TOKEN": "t"}
