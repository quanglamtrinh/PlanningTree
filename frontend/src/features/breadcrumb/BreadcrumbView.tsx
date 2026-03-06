import React, { useRef, useState } from "react";
import type { NodeRecord } from "../../contracts";

/* ──────────────────────────────────────────────
   Helpers
────────────────────────────────────────────── */
function buildBreadcrumb(nodes: NodeRecord[], nodeId: string): NodeRecord[] {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const chain: NodeRecord[] = [];
    const visited = new Set<string>();
    let current: NodeRecord | undefined = byId.get(nodeId);
    while (current && !visited.has(current.id)) {
        visited.add(current.id);
        chain.unshift(current);
        const parentId = typeof current.parent_id === "string" ? current.parent_id : null;
        current = parentId ? byId.get(parentId) : undefined;
    }
    return chain;
}

function nodeDisplayName(node: NodeRecord): string {
    const title =
        typeof node.short_title === "string" && node.short_title.trim()
            ? node.short_title.trim()
            : typeof node.goal_parse?.what === "string"
                ? node.goal_parse.what
                : node.id;
    const num =
        typeof node.hierarchical_number === "string" && node.hierarchical_number.trim()
            ? node.hierarchical_number.trim()
            : null;
    return num ? `${num} · ${title}` : title;
}

/* ──────────────────────────────────────────────
   Chat Panel
────────────────────────────────────────────── */
type ChatMessage = {
    id: string;
    role: "user" | "assistant";
    content: string;
    ts: string;
};

const INITIAL_MESSAGES: ChatMessage[] = [
    {
        id: "1",
        role: "assistant",
        content: "Hello! I'm here to help you plan and break down this node. What would you like to discuss?",
        ts: "now",
    },
];

function ChatPanel({ nodeName }: { nodeName: string }) {
    const [messages, setMessages] = useState<ChatMessage[]>(INITIAL_MESSAGES);
    const [draft, setDraft] = useState("");
    const messagesEndRef = useRef<HTMLDivElement>(null);
    const textareaRef = useRef<HTMLTextAreaElement>(null);

    function scrollToBottom() {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }

    function handleSend() {
        const text = draft.trim();
        if (!text) return;

        const userMsg: ChatMessage = {
            id: `u-${Date.now()}`,
            role: "user",
            content: text,
            ts: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
        };
        // Placeholder assistant reply
        const assistantMsg: ChatMessage = {
            id: `a-${Date.now() + 1}`,
            role: "assistant",
            content: "This is a placeholder response. Chat functionality will be connected to the backend soon.",
            ts: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
        };

        setMessages((prev) => [...prev, userMsg, assistantMsg]);
        setDraft("");
        setTimeout(scrollToBottom, 50);

        // Reset textarea height
        if (textareaRef.current) {
            textareaRef.current.style.height = "auto";
        }
    }

    function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    }

    function handleTextareaInput(e: React.ChangeEvent<HTMLTextAreaElement>) {
        setDraft(e.target.value);
        // Auto-grow
        const el = e.target;
        el.style.height = "auto";
        el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
    }

    return (
        <div className="chat-panel">
            {/* Context pill */}
            <div className="chat-panel__context">
                <svg width="12" height="12" viewBox="0 0 20 20" fill="currentColor" className="chat-panel__context-icon">
                    <path fillRule="evenodd" d="M17.707 9.293a1 1 0 010 1.414l-7 7a1 1 0 01-1.414 0l-7-7A.997.997 0 012 10V5a3 3 0 013-3h5c.256 0 .512.098.707.293l7 7zM5 6a1 1 0 100-2 1 1 0 000 2z" clipRule="evenodd" />
                </svg>
                <span>Context: <strong>{nodeName}</strong></span>
            </div>

            {/* Messages */}
            <div className="chat-messages">
                {messages.map((msg) => (
                    <div
                        key={msg.id}
                        className={`chat-bubble chat-bubble--${msg.role}`}
                    >
                        {msg.role === "assistant" && (
                            <div className="chat-bubble__avatar">
                                <svg width="16" height="16" viewBox="0 0 20 20" fill="currentColor">
                                    <path d="M10 2a8 8 0 100 16A8 8 0 0010 2zm0 14a6 6 0 110-12 6 6 0 010 12z" opacity=".3" />
                                    <path d="M10 4a6 6 0 100 12A6 6 0 0010 4zm1 9H9v-4h2v4zm0-6H9V7h2v2z" />
                                </svg>
                            </div>
                        )}
                        <div className="chat-bubble__body">
                            <p className="chat-bubble__text">{msg.content}</p>
                            <span className="chat-bubble__ts">{msg.ts}</span>
                        </div>
                    </div>
                ))}
                <div ref={messagesEndRef} />
            </div>

            {/* Input bar */}
            <div className="chat-input-bar">
                <div className="chat-input-bar__inner">
                    <textarea
                        ref={textareaRef}
                        className="chat-input-bar__textarea"
                        placeholder="Message…"
                        rows={1}
                        value={draft}
                        onChange={handleTextareaInput}
                        onKeyDown={handleKeyDown}
                    />
                    <button
                        type="button"
                        className={`chat-input-bar__send${draft.trim() ? " is-ready" : ""}`}
                        onClick={handleSend}
                        disabled={!draft.trim()}
                        title="Send (Enter)"
                        aria-label="Send message"
                    >
                        <svg width="16" height="16" viewBox="0 0 20 20" fill="currentColor">
                            <path d="M10.894 2.553a1 1 0 00-1.788 0l-7 14a1 1 0 001.169 1.409l5-1.429A1 1 0 009 15.571V11a1 1 0 112 0v4.571a1 1 0 00.725.962l5 1.428a1 1 0 001.17-1.408l-7-14z" />
                        </svg>
                    </button>
                </div>
                <p className="chat-input-bar__hint">Enter to send · Shift+Enter for new line</p>
            </div>
        </div>
    );
}

/* ──────────────────────────────────────────────
   Info Panel
────────────────────────────────────────────── */
function InfoPanel({ node }: { node: NodeRecord | null }) {
    return (
        <div className="bc-placeholder-panel">
            <svg className="bc-placeholder-panel__icon" viewBox="0 0 64 64" fill="none">
                <circle cx="32" cy="32" r="26" stroke="currentColor" strokeWidth="2.5" />
                <path d="M32 20v2M32 28v16" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
            </svg>
            <p className="bc-placeholder-panel__title">Info</p>
            <p className="bc-placeholder-panel__sub">
                Node metadata and details for <strong>{node ? nodeDisplayName(node) : "this node"}</strong> will appear here.
            </p>
        </div>
    );
}

/* ──────────────────────────────────────────────
   Spec Panel
────────────────────────────────────────────── */
function SpecPanel({ node }: { node: NodeRecord | null }) {
    return (
        <div className="bc-placeholder-panel">
            <svg className="bc-placeholder-panel__icon" viewBox="0 0 64 64" fill="none">
                <rect x="10" y="8" width="44" height="48" rx="5" stroke="currentColor" strokeWidth="2.5" />
                <path d="M18 22h28M18 30h20M18 38h24M18 46h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
            <p className="bc-placeholder-panel__title">Spec</p>
            <p className="bc-placeholder-panel__sub">
                Specification document for <strong>{node ? nodeDisplayName(node) : "this node"}</strong> will appear here.
            </p>
        </div>
    );
}

/* ──────────────────────────────────────────────
   Explorer sidebar items
────────────────────────────────────────────── */
type TabId = "chat" | "info" | "spec";

const TABS: { id: TabId; label: string; icon: React.ReactNode }[] = [
    {
        id: "chat",
        label: "Chat",
        icon: (
            <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor">
                <path fillRule="evenodd" d="M18 10c0 3.866-3.582 7-8 7a8.841 8.841 0 01-4.083-.98L2 17l1.338-3.123C2.493 12.767 2 11.434 2 10c0-3.866 3.582-7 8-7s8 3.134 8 7zM7 9H5v2h2V9zm8 0h-2v2h2V9zM9 9h2v2H9V9z" clipRule="evenodd" />
            </svg>
        ),
    },
    {
        id: "info",
        label: "Info",
        icon: (
            <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor">
                <path fillRule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clipRule="evenodd" />
            </svg>
        ),
    },
    {
        id: "spec",
        label: "Spec",
        icon: (
            <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor">
                <path fillRule="evenodd" d="M4 4a2 2 0 012-2h4.586A2 2 0 0112 2.586L15.414 6A2 2 0 0116 7.414V16a2 2 0 01-2 2H6a2 2 0 01-2-2V4zm2 6a1 1 0 011-1h6a1 1 0 110 2H7a1 1 0 01-1-1zm1 3a1 1 0 100 2h6a1 1 0 100-2H7z" clipRule="evenodd" />
            </svg>
        ),
    },
];

/* ──────────────────────────────────────────────
   BreadcrumbView (root export)
────────────────────────────────────────────── */
type Props = {
    nodeId: string;
    nodes: NodeRecord[];
    onBack: () => void;
};

export function BreadcrumbView({ nodeId, nodes, onBack }: Props) {
    const [activeTab, setActiveTab] = useState<TabId>("chat");
    const crumbs = buildBreadcrumb(nodes, nodeId);
    const targetNode = nodes.find((n) => n.id === nodeId) ?? null;
    const nodeName = targetNode ? nodeDisplayName(targetNode) : nodeId;

    return (
        <div className="breadcrumb-view">
            {/* ── Top header: back + breadcrumb trail ── */}
            <div className="breadcrumb-view__header">
                <button type="button" className="breadcrumb-view__back" onClick={onBack} title="Back to graph">
                    <svg width="14" height="14" viewBox="0 0 20 20" fill="currentColor">
                        <path fillRule="evenodd" d="M12.707 5.293a1 1 0 010 1.414L9.414 10l3.293 3.293a1 1 0 01-1.414 1.414l-4-4a1 1 0 010-1.414l4-4a1 1 0 011.414 0z" clipRule="evenodd" />
                    </svg>
                    Back to Graph
                </button>

                <nav className="breadcrumb-trail" aria-label="Node ancestry">
                    {crumbs.map((crumb, idx) => (
                        <React.Fragment key={crumb.id}>
                            {idx > 0 && <span className="breadcrumb-trail__sep" aria-hidden>/</span>}
                            <span className={`breadcrumb-trail__item${crumb.id === nodeId ? " breadcrumb-trail__item--active" : ""}`}>
                                {nodeDisplayName(crumb)}
                            </span>
                        </React.Fragment>
                    ))}
                </nav>
            </div>

            {/* ── Body: explorer sidebar + content ── */}
            <div className="breadcrumb-layout">
                {/* Left explorer */}
                <aside className="breadcrumb-explorer">
                    {TABS.map((tab) => (
                        <button
                            key={tab.id}
                            type="button"
                            className={`breadcrumb-explorer__item${activeTab === tab.id ? " breadcrumb-explorer__item--active" : ""}`}
                            onClick={() => setActiveTab(tab.id)}
                            title={tab.label}
                            aria-label={tab.label}
                        >
                            <span className="breadcrumb-explorer__icon">{tab.icon}</span>
                            <span className="breadcrumb-explorer__label">{tab.label}</span>
                        </button>
                    ))}
                </aside>

                {/* Right content */}
                <div className="breadcrumb-content">
                    {activeTab === "chat" && <ChatPanel nodeName={nodeName} />}
                    {activeTab === "info" && <InfoPanel node={targetNode} />}
                    {activeTab === "spec" && <SpecPanel node={targetNode} />}
                </div>
            </div>
        </div>
    );
}
