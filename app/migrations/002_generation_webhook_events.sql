
CREATE OR REPLACE FUNCTION enqueue_generation_webhook_event()
RETURNS TRIGGER AS $$
DECLARE
    event_type TEXT;
    event_id TEXT;
    event_payload JSONB;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'queued' THEN
            RETURN NEW;
        END IF;

        event_type := 'generation.queued';
    ELSE
        IF OLD.status IS NOT DISTINCT FROM NEW.status THEN
            RETURN NEW;
        END IF;

        event_type := CASE NEW.status
            WHEN 'running' THEN 'generation.running'
            WHEN 'succeeded' THEN 'generation.succeeded'
            WHEN 'failed' THEN 'generation.failed'
            ELSE NULL
        END;
    END IF;

    IF event_type IS NULL THEN
        RETURN NEW;
    END IF;

    event_id := 'evt_' || replace(gen_random_uuid()::TEXT, '-', '');

    event_payload := jsonb_build_object(
        'id', event_id,
        'type', event_type,
        'created', extract(epoch FROM now())::BIGINT,
        'data', jsonb_build_object(
            'job_id', NEW.id,
            'status', NEW.status,
            'duration_sec', NEW.duration_sec,
            'license', NEW.license,
            'instrumental', NEW.instrumental,
            'mode', NEW.mode,
            'credits_charged', NEW.credits_charged,
            'error_code', NEW.error_code
        )
    );

    INSERT INTO webhook_deliveries (
        id,
        endpoint_id,
        event_id,
        payload
    )
    SELECT
        'whd_' || replace(gen_random_uuid()::TEXT, '-', ''),
        e.id,
        event_id,
        event_payload
    FROM webhook_endpoints e
    WHERE e.account_id = NEW.account_id
      AND e.enabled = TRUE
      AND event_type = ANY(e.events);

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER generation_webhook_events
AFTER INSERT OR UPDATE OF status ON jobs
FOR EACH ROW
EXECUTE FUNCTION enqueue_generation_webhook_event();
