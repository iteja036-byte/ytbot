import { PIPELINE_API_URL } from '../lib/constants';

export interface StartResponse {
  execution_id: string;
}

export interface StatusResponse {
  execution_id: string;
  status: string;
  output_path: string | null;
  error: string | null;
}

export interface PipelineEvent {
  schema_version: string;
  job_id: string;
  stage: string | null;
  progress: number;
  severity: string;
  timestamp: string;
  message: string;
  payload: Record<string, unknown>;
  event_type: string;
}

export class PipelineClientError extends Error {
  constructor(
    message: string,
    public statusCode?: number,
  ) {
    super(message);
    this.name = 'PipelineClientError';
  }
}

export class PipelineClient {
  private baseUrl: string;

  constructor(baseUrl: string = PIPELINE_API_URL) {
    this.baseUrl = baseUrl;
  }

  async startPipeline(prompt: string): Promise<StartResponse> {
    const res = await fetch(`${this.baseUrl}/api/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt }),
    });
    if (!res.ok) {
      const body = await res.text().catch(() => '');
      throw new PipelineClientError(
        body || `Failed to start pipeline (HTTP ${res.status})`,
        res.status,
      );
    }
    return res.json();
  }

  async getStatus(executionId: string): Promise<StatusResponse> {
    const res = await fetch(`${this.baseUrl}/api/pipeline/${executionId}/status`);
    if (!res.ok) {
      throw new PipelineClientError(`Failed to get status (HTTP ${res.status})`, res.status);
    }
    return res.json();
  }

  streamEvents(
    executionId: string,
    onEvent: (event: PipelineEvent) => void,
    onError: (error: Error) => void,
    onComplete: () => void,
  ): () => void {
    const url = `${this.baseUrl}/api/pipeline/${executionId}/stream`;
    const eventSource = new EventSource(url);

    let done = false;

    eventSource.onmessage = (msg) => {
      try {
        const event: PipelineEvent = JSON.parse(msg.data);
        onEvent(event);
        if (event.event_type === 'pipeline.completed' || event.event_type === 'pipeline.failed') {
          done = true;
          eventSource.close();
          onComplete();
        }
      } catch {
        // ignore malformed events
      }
    };

    eventSource.onerror = () => {
      eventSource.close();
      if (done) return;
      onError(new Error('Connection to pipeline stream lost'));
      onComplete();
    };

    return () => {
      eventSource.close();
    };
  }

  getOutputUrl(executionId: string, outputPath: string): string {
    const filename = outputPath.replace(/\\/g, '/').split('/').pop() || outputPath;
    return `${this.baseUrl}/api/pipeline/output/${executionId}/${filename}`;
  }
}
