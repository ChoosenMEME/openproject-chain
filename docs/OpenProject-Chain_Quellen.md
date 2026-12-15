# Quellen- und Literaturverzeichnis – KI-Agenten mit LangChain und LangGraph

**Abrufdatum aller Online-Quellen:** 15.12.2026<br>
**Zitierstil:** Autor-Jahr in Anlehnung an APA 7

---

## 1. Wissenschaftliche Fachliteratur & Standards

1. **Anthropic.** (2024, 19. Dezember). *Building Effective Agents*. https://www.anthropic.com/research/building-effective-agents (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 11, 37, 47, 48, 60, 62, 70.<br>
   *Belegte Aussagen:* Abgrenzung von Workflows und autonomen Agenten; Workflow-Muster (Prompt Chaining, Routing, Parallelization, Evaluator-Optimizer); Vermeidung unnötiger Komplexität.

2. **Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T., & Fritz, M.** (2023). Not what you've signed up for: Compromising Real-World LLM-Integrated Applications with Indirect Prompt Injection. *Proceedings of the 16th ACM Workshop on Artificial Intelligence and Security (AISec '23)*. https://arxiv.org/abs/2302.12173 (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 59, 70.<br>
   *Belegte Aussagen:* Konzept und Angriffsvektor der Indirect Prompt Injection über externe Datenquellen.

3. **Jimenez, C. E., Yang, J., Wettig, A., Yao, S., Pei, K., Press, O., & Narasimhan, K.** (2024). SWE-bench: Can Language Models Resolve Real-World GitHub Issues? *ICLR 2024*. https://arxiv.org/abs/2310.06770 (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 61, 70.<br>
   *Belegte Aussagen:* Beispiel eines domänenspezifischen Benchmarks zur Evaluation agentischer Systeme gegen reale Test-Suites.

4. **National Institute of Standards and Technology (NIST).** (2024, Juli). *Artificial Intelligence Risk Management Framework: Generative Artificial Intelligence Profile (NIST AI 600-1)*. https://doi.org/10.6028/NIST.AI.600-1 (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 14, 55, 61, 70.<br>
   *Belegte Aussagen:* Risiko- und Evaluationsdimensionen generativer KI-Systeme (u. a. Verlässlichkeit, Informationssicherheit, Governance, menschliche Aufsicht).

5. **OWASP GenAI Security Project.** (o. J.). *OWASP Top 10 for Large Language Model Applications (LLM01: Prompt Injection)* & *LLM Prompt Injection Prevention Cheat Sheet*. https://genai.owasp.org/llm-top-10/ | https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 14, 55, 59, 70.<br>
   *Belegte Aussagen:* Risiko-Einordnung von Prompt Injection, unzureichender Schutz durch reine System-Prompts, Prinzipien wie Least Privilege und Defense in Depth.

6. **Russell, S. J., & Norvig, P.** (2021). *Artificial Intelligence: A Modern Approach* (4th ed., Kap. 2). Pearson.<br>
   *Verwendet auf:* Folien 10, 11, 70.<br>
   *Belegte Aussagen:* Klassische Definition intelligenter Agenten (Wahrnehmung über Sensoren, Aktion über Aktuatoren, Umgebung, Zielorientierung).

7. **Wooldridge, M.** (2009). *An Introduction to MultiAgent Systems* (2nd ed., Kap. 2). John Wiley & Sons.<br>
   *Verwendet auf:* Folien 10, 70.<br>
   *Belegte Aussagen:* Autonomie, Reaktivität, Proaktivität und zielgerichtetes Handeln in dynamischen Umgebungen.

8. **Yao, S., Zhao, J., Yu, D., Du, N., Shafran, I., Narasimhan, K., & Cao, Y.** (2023). ReAct: Synergizing Reasoning and Acting in Language Models. *ICLR 2023*. https://arxiv.org/abs/2210.03629 (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 12, 70.<br>
   *Belegte Aussagen:* Verzahnung von schrittweisem Reasoning und Tool-Aktionen mit Rückkopplung aus der Umgebung.

---

## 2. Offizielle technische Dokumentationen & Unternehmensquellen

9. **A2A Project / Linux Foundation.** (o. J.). *Agent2Agent (A2A) Protocol Specification*. https://a2a-protocol.org/ (Abruf: 15.12.2026).<br>
   *Verwendet auf:* Folien 62, 71 (Ausblick).

10. **GWDG.** (o. J.). *SAIA / Chat AI Documentation*. https://docs.ai.gwdg.de/ | https://docs.hpc.gwdg.de/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 6, 19, 71.

11. **LangChain, Inc.** (2024–2026). *Unternehmens- & Release-Ankündigungen (v0.1–v1.0, Series A–C)*. https://blog.langchain.com/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 16, 17, 71.<br>
    *Belegte Aussagen:* Open-Source-Gründung Okt. 2022 durch Harrison Chase, Unternehmensgründung mit Ankush Gola (2023), Seed (Benchmark, $10 Mio.), Series A & LangSmith GA (Sequoia Capital, Feb. 2024), Modularisierung v0.1–v0.3 (`langchain-core`, `langchain-community`), LangChain 1.0 (`create_agent()`, Middleware, `langchain-classic`) & Series B (IVP, $125 Mio., Okt. 2025), Series C (CapitalG, $300 Mio., Nov. 2026).

12. **LangChain, Inc.** (o. J.). *LangChain Python Docs (Overview, Agents, Tools, Models, Messages, Structured Output)* & *langchain-core Reference*. https://docs.langchain.com/oss/python/langchain/overview | https://docs.langchain.com/oss/python/langchain/agents | https://docs.langchain.com/oss/python/langchain/tools | https://docs.langchain.com/oss/python/langchain/models | https://docs.langchain.com/oss/python/langchain/structured-output | https://reference.langchain.com/python/langchain-core/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 16, 17, 18, 19, 20, 21, 22, 23, 25, 26, 30, 31, 33, 65, 66, 71.

13. **LangChain, Inc.** (o. J.). *LangGraph Python Docs (Overview, Graph API, Workflows & Agents, Persistence, Interrupts)*. https://docs.langchain.com/oss/python/langgraph/overview | https://docs.langchain.com/oss/python/langgraph/graph-api | https://docs.langchain.com/oss/python/langgraph/workflows-agents | https://docs.langchain.com/oss/python/langgraph/persistence | https://docs.langchain.com/oss/python/langgraph/interrupts (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 37, 38, 39, 40, 43, 44, 47, 48, 49, 50, 51, 53, 54, 55, 56, 57, 67, 68, 69, 71.

14. **LangChain, Inc.** (o. J.). *LangSmith Documentation (Observability, Evaluation, Studio, Deployment)*. https://docs.langchain.com/langsmith/home (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 18, 62, 71.

15. **Langfuse GmbH.** (o. J.). *Langfuse Open Source LLM Engineering Documentation*. https://langfuse.com/docs (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 62, 71 (Ausblick).

16. **Model Context Protocol.** (o. J.). *Specification & Documentation*. https://modelcontextprotocol.io/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 10, 23, 71.

17. **OpenProject GmbH.** (o. J.). *OpenProject Documentation (API v3 & MCP Server)*. https://www.openproject.org/docs/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 4, 7, 23, 57, 71.

18. **Pydantic Services Inc.** (o. J.). *Pydantic Documentation*. https://docs.pydantic.dev/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 29, 33, 66, 71.

19. **Python Software Foundation.** (o. J.). *Python 3 Documentation (`datetime`, `typing`, `operator`)*. https://docs.python.org/3/ (Abruf: 15.12.2026).<br>
    *Verwendet auf:* Folien 21, 39, 40, 71.

---

## 3. Hinweis zur Modellrechnung auf Folie 60

- **Fehlerfortpflanzung ($P = p^n$):** Bei den angegebenen Werten ($95{,}0\%$, $77{,}4\%$, $59{,}9\%$, $35{,}8\%$ für $n \in \{1, 5, 10, 20\}$ bei $p = 0{,}95$) handelt es sich ausdrücklich um eine **theoretische mathematische Modellrechnung** unter Annahme statistisch unabhängiger Schritte mit identischer Erfolgswahrscheinlichkeit $p$ – nicht um empirisch gemessene Fehlerquoten von LangChain oder LangGraph.
