{
    "name": "LLM Assistant - Read-Only API Access",
    "summary": "Dedicated read-only security group for the T25 LLM conversational assistant",
    "version": "18.0.1.0.0",
    "category": "Hidden/Tools",
    "author": "Neatu Andrei",
    "license": "LGPL-3",
    "depends": ["sale_stock", "account"],
    "data": [
        "security/llm_security.xml",
        "security/ir.model.access.csv",
    ],
    "installable": True,
    "application": False,
}
