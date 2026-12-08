// Learn SPADE — course syllabus.
// Single source of truth for the /learn landing page, the lesson sidebar and
// the previous/next navigation. A lesson only gets a link once `ready` is true
// (i.e. its page exists under src/pages/learn/<slug>.astro).

export interface Lesson {
  slug: string;
  title: string;
  minutes?: number;
  exercises?: number;
  ready?: boolean;
}

export interface Section {
  id: string;
  title: string;
  blurb: string;
  icon: string; // bootstrap-icon name without the bi- prefix
  color: string;
  lessons: Lesson[];
}

export const sections: Section[] = [
  {
    id: "first-steps",
    title: "First steps",
    blurb: "What an agent is, installing SPADE and running your first one.",
    icon: "rocket-takeoff",
    color: "#2f6bff",
    lessons: [
      {
        slug: "what-is-an-agent",
        title: "What is an agent (and a multi-agent system)",
        minutes: 5,
        exercises: 3,
        ready: true,
      },
      {
        slug: "install-and-run",
        title: "Install SPADE with `uv`",
        minutes: 4,
        exercises: 3,
        ready: true,
      },
      {
        slug: "your-first-agent",
        title: "Your first agent and its lifecycle",
        minutes: 6,
        exercises: 3,
        ready: true,
      },
    ],
  },
  {
    id: "behaviours",
    title: "Behaviours",
    blurb: "The tasks an agent runs: one-shot, cyclic, periodic and state machines.",
    icon: "arrow-repeat",
    color: "#06b6d4",
    lessons: [
      { slug: "oneshot-and-cyclic", title: "OneShot and Cyclic behaviours", minutes: 6, exercises: 3, ready: true },
      { slug: "periodic-and-timeout", title: "Periodic and Timeout behaviours", minutes: 5, exercises: 3, ready: true },
      { slug: "behaviour-lifecycle", title: "Hooks, `kill` and `join`", minutes: 6, exercises: 3, ready: true },
      { slug: "fsm", title: "Finite state machines", minutes: 7, exercises: 3, ready: true },
    ],
  },
  {
    id: "communication",
    title: "Communication",
    blurb: "Sending, receiving and filtering messages between agents.",
    icon: "chat-dots",
    color: "#10b981",
    lessons: [
      { slug: "messages", title: "Messages: send and receive", minutes: 6, exercises: 3, ready: true },
      { slug: "templates", title: "Templates: filtering what you receive", minutes: 6, exercises: 3, ready: true },
      { slug: "performatives", title: "FIPA performatives and metadata", minutes: 6, exercises: 3, ready: true },
      { slug: "request-reply", title: "Request–reply patterns", minutes: 7, exercises: 3, ready: true },
    ],
  },
  {
    id: "llm-agents-1",
    title: "LLM agents I",
    blurb: "Give an agent a language model, tools, memory and guardrails.",
    icon: "stars",
    color: "#8b5cf6",
    lessons: [
      { slug: "first-llm-agent", title: "Your first LLM agent", minutes: 7, exercises: 3, ready: true },
      { slug: "llm-tools", title: "Tools: letting the model act", minutes: 7, exercises: 3, ready: true },
      { slug: "llm-memory", title: "Memory and context", minutes: 6, exercises: 3, ready: true },
      { slug: "llm-guardrails", title: "Guardrails", minutes: 6, exercises: 3, ready: true },
    ],
  },
  {
    id: "coordination",
    title: "Coordination",
    blurb: "Presence, negotiation protocols and group communication.",
    icon: "diagram-3",
    color: "#f59e0b",
    lessons: [
      { slug: "presence", title: "Presence and contacts", minutes: 6, exercises: 3, ready: true },
      { slug: "contract-net", title: "Contract Net: delegating by negotiation", minutes: 8, exercises: 3, ready: true },
      { slug: "pubsub", title: "Publish–subscribe", minutes: 6, exercises: 3, ready: true },
      { slug: "agents-creating-agents", title: "Agents creating agents", minutes: 6, exercises: 3, ready: true },
    ],
  },
  {
    id: "llm-agents-2",
    title: "LLM agents II",
    blurb: "MCP, retrieval, humans in the loop and teams of LLM agents.",
    icon: "cpu",
    color: "#d946ef",
    lessons: [
      { slug: "llm-mcp", title: "MCP servers", minutes: 7, exercises: 3, ready: true },
      { slug: "llm-retrieval", title: "Retrieval", minutes: 7, exercises: 3, ready: true },
      { slug: "human-in-the-loop", title: "Human-in-the-loop", minutes: 6, exercises: 3, ready: true },
      { slug: "llm-routing", title: "Agents as tools, routing and workflows", minutes: 7, exercises: 3, ready: true },
    ],
  },
  {
    id: "cognitive-agents",
    title: "Cognitive agents",
    blurb: "Beliefs, goals and plans with BDI, plus artifacts and norms.",
    icon: "lightbulb",
    color: "#ec4899",
    lessons: [
      { slug: "bdi-agentspeak", title: "BDI and AgentSpeak", minutes: 8, exercises: 3, ready: true },
      { slug: "artifacts", title: "Artifacts", minutes: 6, exercises: 3, ready: true },
      { slug: "norms", title: "Norms", minutes: 7, exercises: 3, ready: true },
    ],
  },
  {
    id: "to-production",
    title: "To production",
    blurb: "A real XMPP server, monitoring, testing and a final project.",
    icon: "hdd-network",
    color: "#14b8a6",
    lessons: [
      { slug: "real-xmpp-server", title: "Running on a real XMPP server", minutes: 7, exercises: 3, ready: true },
      { slug: "web-testing-debugging", title: "Web interface, testing and debugging", minutes: 8, exercises: 3, ready: true },
      { slug: "capstone", title: "Capstone project", minutes: 15, exercises: 3, ready: true },
    ],
  },
];

export const allLessons = sections.flatMap((section, sectionIndex) =>
  section.lessons.map((lesson) => ({ ...lesson, section, sectionIndex })),
);

export const totalLessons = allLessons.length;
export const firstLesson = allLessons.find((l) => l.ready)!;

export function getLesson(slug: string) {
  const index = allLessons.findIndex((l) => l.slug === slug);
  if (index === -1) throw new Error(`Unknown lesson slug: ${slug}`);
  return {
    ...allLessons[index],
    index,
    number: index + 1,
    prev: allLessons[index - 1],
    next: allLessons[index + 1],
  };
}

/** Lesson titles use `backticks` for inline code. */
export function titleHtml(title: string) {
  return title
    .replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]!)
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}

export function titleText(title: string) {
  return title.replace(/`/g, "");
}

export const pad2 = (n: number) => String(n).padStart(2, "0");
