"""Tool definitions shown to the student model in every exported example."""

TRACKER_TOOLS = [
    {
        "name": "list_runs",
        "description": "List runs in the current project, newest first.",
        "parameters": {
            "type": "object",
            "properties": {
                "tag": {"type": "string", "description": "Only runs carrying this tag."},
                "state": {"type": "string", "enum": ["running", "finished", "crashed"]},
                "limit": {"type": "integer", "default": 50},
            },
        },
    },
    {
        "name": "get_run",
        "description": "Config, state, tags and progress of one run in the current project.",
        "parameters": {
            "type": "object",
            "properties": {"run": {"type": "string"}},
            "required": ["run"],
        },
    },
    {
        "name": "get_metric",
        "description": "One value of a logged metric: at a given step, or aggregated over the run (last, min, max).",
        "parameters": {
            "type": "object",
            "properties": {
                "run": {"type": "string"},
                "key": {"type": "string"},
                "agg": {"type": "string", "enum": ["last", "min", "max"], "default": "last"},
                "step": {"type": "integer"},
            },
            "required": ["run", "key"],
        },
    },
    {
        "name": "get_history",
        "description": "The logged series of a metric, sampled every N steps.",
        "parameters": {
            "type": "object",
            "properties": {
                "run": {"type": "string"},
                "key": {"type": "string"},
                "every": {"type": "integer", "default": 500},
            },
            "required": ["run", "key"],
        },
    },
]

TOOLSET_VERSION = "tracker-tools-3"
