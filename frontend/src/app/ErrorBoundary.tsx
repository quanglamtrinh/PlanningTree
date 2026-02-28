import React from "react";

type Props = {
  children: React.ReactNode;
};

type State = {
  hasError: boolean;
  message: string;
};

export class ErrorBoundary extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(error: unknown): State {
    return {
      hasError: true,
      message: error instanceof Error ? error.message : String(error)
    };
  }

  componentDidCatch(error: unknown) {
    // keep browser console detail for local debugging
    // eslint-disable-next-line no-console
    console.error("UI render error:", error);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: 16 }}>
          <section className="panel error-banner">
            UI crashed while rendering. Refresh page. Detail: {this.state.message}
          </section>
        </div>
      );
    }
    return this.props.children;
  }
}

