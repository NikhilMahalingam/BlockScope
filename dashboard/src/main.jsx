import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/manrope';
import '@phosphor-icons/web/regular';
import './styles.css';

const sources = {
  all: { label: 'All alerts', icon: 'squares-four', color: 'green' },
  acoustic: { label: 'Sound alerts', singular: 'Sound', icon: 'waveform', color: 'blue' },
  scent: { label: 'Scent alerts', singular: 'Scent', icon: 'wind', color: 'amber' },
};
const unknownSource = { singular: 'Unknown source', icon: 'bell', color: 'green' };
const ranges = { all: 'All time', 1: 'Last 24 hours', 7: 'Last 7 days', 30: 'Last 30 days' };
const ticketStatuses = { open: 'Open', in_review: 'In review', resolved: 'Resolved' };
const smsLabels = {
  submitting: 'Submitting to Twilio',
  submitted: 'Accepted by Twilio',
  failed: 'Rejected by Twilio',
  unknown: 'Check Twilio logs',
};
const dateFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
const clockFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
const title = (value) => String(value).replaceAll('_', ' ').replace(/^./, (char) => char.toUpperCase());

function parseDate(value) {
  return value && Number.isFinite(Date.parse(value)) ? new Date(value) : null;
}

function Icon({ name, className = '' }) {
  return <i className={`ph ph-${name} ${className}`} aria-hidden="true" />;
}

function useAlerts() {
  const [feed, setFeed] = useState(null);
  const [networkError, setNetworkError] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshCount, setRefreshCount] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let inFlight = false;
    let receivedLive = false;
    async function load(manual = false) {
      if (inFlight) return;
      inFlight = true;
      if (manual) setRefreshing(true);
      try {
        const response = await fetch('/api/alerts', {
          signal: controller.signal, cache: 'no-store',
        });
        if (!response.ok) throw new Error('Alert feed unavailable');
        const payload = await response.json();
        if (!controller.signal.aborted) {
          if (!receivedLive) setFeed(payload);
          setNetworkError(false);
        }
      } catch {
        if (!controller.signal.aborted) setNetworkError(true);
      } finally {
        inFlight = false;
        if (!controller.signal.aborted) setRefreshing(false);
      }
    }

    load(refreshCount > 0);
    const live = new EventSource('/api/alerts/live');
    live.onmessage = (event) => {
      receivedLive = true;
      setFeed(JSON.parse(event.data));
      setNetworkError(false);
    };
    live.onerror = () => setNetworkError(true);
    return () => {
      controller.abort();
      live.close();
    };
  }, [refreshCount]);
  return { feed, networkError, refreshing, refresh: () => setRefreshCount((n) => n + 1) };
}

function Sidebar({ source, onSource, feed, offline }) {
  const demo = feed?.mode === 'demo';
  const ready = feed?.state === 'ready' && !offline;
  const lastSync = parseDate(feed?.updatedAt);
  return (
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="BlockScope home">
        <span className="brand-mark"><Icon name="crosshair" /></span>
        <span>BlockScope<small>Monitoring console</small></span>
      </a>
      <div className="nav-section">
        <h2>MONITORING</h2>
        <nav aria-label="Alert sources">
          {Object.entries(sources).map(([key, item]) => (
            <button type="button" key={key} className={source === key ? 'nav-item current' : 'nav-item'}
              aria-pressed={source === key} onClick={() => onSource(key)}>
              <Icon name={item.icon} />{item.label}
            </button>
          ))}
        </nav>
      </div>
      <div className="connection-card">
        <Icon name={demo ? 'flask' : 'database'} />
        <div>
          <strong>{demo ? 'Demo workspace' : 'Cloud Firestore'}</strong>
          <small>{offline ? 'Connection unavailable' : demo ? 'Sample events only' : ready ?
            (lastSync ? `Updated ${clockFormat.format(lastSync)}` : 'Connected') : 'Connecting…'}</small>
        </div>
      </div>
    </aside>
  );
}

function Status({ value }) {
  const state = ['unverified', 'in_review'].includes(value) ? 'pending'
    : ['confirmed', 'resolved'].includes(value) ? 'confirmed' : 'neutral';
  return <span className={`review-status ${state}`}><span />{title(value)}</span>;
}

function TicketReview({ item, reportsEnabled, demo, onStatusSaved }) {
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const status = draft?.status ?? item.ticket_status;
  async function update(event) {
    event.preventDefault();
    if (busy || !draft || status === item.ticket_status) return;
    setBusy(true);
    setError('');
    setSaved(false);
    try {
      const response = await fetch(`/api/tickets/${encodeURIComponent(item.id)}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expected: draft.expected, status }),
      });
      if (response.ok || response.status === 409) {
        onStatusSaved(await response.json());
        setDraft(null);
        if (response.status === 409) {
          setError('This ticket changed while you were editing. Review the current status and try again.');
        } else {
          setSaved(true);
        }
      } else if (!response.ok) {
        setError('Could not save the ticket status. Try again.');
      }
    } catch {
      setError('The server connection was interrupted. Refresh to check the ticket status.');
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="evidence ticket-review" aria-label="Ticket review">
      <form onSubmit={update}>
        <label htmlFor="ticket-status">Ticket status</label>
        <div className="status-controls">
          <select id="ticket-status" value={status} disabled={busy}
            onChange={(event) => {
              setError('');
              setSaved(false);
              const next = event.target.value;
              setDraft(next === item.ticket_status ? null : { status: next, expected: draft?.expected ?? item.ticket_status });
            }}>
            {Object.entries(ticketStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <button type="submit" className="refresh" disabled={busy || status === item.ticket_status}>
            {busy ? 'Saving…' : 'Save status'}
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        {saved && <p role="status">Status saved.</p>}
      </form>
      <h3><Icon name="note-pencil" /> {demo ? 'Sample report' : 'AI draft for staff review'}</h3>
      {item.report ? <dl>
        <div><dt>Summary</dt><dd>{item.report.summary}</dd></div>
        <div><dt>What to verify</dt><dd>{item.report.verification}</dd></div>
        {item.report.suggested_response && <div><dt>Suggested response</dt><dd>{item.report.suggested_response}</dd></div>}
      </dl> : <p>{reportsEnabled ? 'Report pending. Review the sensor evidence while it is prepared.'
        : 'AI reports are disabled. Review the sensor evidence below.'}</p>}
    </section>
  );
}

function AlertPhoto({ item }) {
  const [failed, setFailed] = useState(false);
  return <section className="evidence">
    <h3><Icon name="camera" /> Alert photo</h3>
    {!item.hasPhoto ? <p>No photo was attached to this alert.</p> :
      failed ? <p>Couldn’t load the photo. <button onClick={() => setFailed(false)}>Retry</button></p> :
      <img className="alert-photo" src={`/api/alerts/${encodeURIComponent(item.id)}/photo`}
        alt={`Camera snapshot for the ${item.label} alert`} onError={() => setFailed(true)} />}
  </section>;
}

function AlertDetails({ item, reportsEnabled, demo, onClose, onStatusSaved }) {
  const dialog = useRef(null);
  useEffect(() => {
    dialog.current.showModal();
  }, []);
  const type = sources[item?.source] ?? unknownSource;
  const detected = parseDate(item?.detected_at);
  const stored = parseDate(item?.stored_at);
  const evidence = item?.evidence ?? {};
  return (
    <dialog className="details" aria-labelledby="ticket-details-title" ref={dialog} onClose={onClose}>
      <div className="details-content">
        <div className="panel-heading details-heading">
          <h2 id="ticket-details-title">Ticket details</h2>
          <button type="button" className="refresh" autoFocus onClick={() => dialog.current.close()}>
            <Icon name="arrow-left" /> Back to tickets
          </button>
        </div>
        {item ? (
          <>
            <div className="selected-alert">
              <span className={`icon-box ${type.color}`}><Icon name={type.icon} /></span>
              <div><h3>{title(item.label)}</h3><p>{type.singular} event</p></div>
              <Status value={item.status} />
            </div>
            <dl className="metadata">
              <div><dt><Icon name="cpu" /> Device</dt><dd>{item.device_id}</dd></div>
              <div><dt><Icon name="broadcast" /> Sensor ID</dt><dd>{item.sensor_id ?? 'Not recorded'}</dd></div>
              <div><dt><Icon name="map-pin" /> Location</dt><dd>{item.location ?? 'Not recorded'}</dd></div>
              <div><dt><Icon name="clock" /> Detected</dt><dd>{detected ? `${dateFormat.format(detected)} · ${clockFormat.format(detected)}` : 'Unavailable'}</dd></div>
              <div><dt><Icon name="cloud-check" /> Stored</dt><dd>{stored ? `${dateFormat.format(stored)} · ${clockFormat.format(stored)}` : 'Unavailable'}</dd></div>
            </dl>
            {item.smsState && <dl className="metadata"><div>
              <dt>SMS alert</dt><dd>{smsLabels[item.smsState]}</dd>
            </div></dl>}
            <TicketReview item={item} reportsEnabled={reportsEnabled} demo={demo} onStatusSaved={onStatusSaved} />
            <AlertPhoto key={item.id} item={item} />
            <div className="evidence">
              <h3><Icon name="wave-sine" /> Model evidence</h3>
              <dl>
                {evidence.model && <div><dt>Model</dt><dd>{evidence.model === 'yamnet' ? 'YAMNet' : title(evidence.model)}</dd></div>}
                {evidence.model_label && <div><dt>Model label</dt><dd>{evidence.model_label}</dd></div>}
                {typeof evidence.model_score === 'number' && <div><dt>Model score</dt><dd className="score">{evidence.model_score.toFixed(2)}</dd></div>}
                {typeof evidence.distance === 'number' && <div><dt>Model distance</dt><dd className="score">{evidence.distance.toFixed(2)}</dd></div>}
                {typeof evidence.margin_gap === 'number' && <div><dt>Decision margin gap</dt><dd className="score">{evidence.margin_gap.toFixed(2)}</dd></div>}
                {Object.entries(evidence.scores ?? {}).map(([label, score]) =>
                  <div key={label}><dt>{title(label)} score</dt><dd className="score">{score.toFixed(2)}</dd></div>)}
                {evidence.trigger_sensor && <div><dt>Trigger sensor</dt><dd>{evidence.trigger_sensor.toUpperCase()}</dd></div>}
                {evidence.window_samples && <div><dt>Window</dt><dd>{evidence.window_samples} samples</dd></div>}
                {evidence.possible_subtype && <div><dt>Possible subtype</dt><dd>{evidence.possible_subtype}</dd></div>}
              </dl>
              {Object.keys(evidence).length === 0 && <p>No model evidence recorded.</p>}
            </div>
            <div className="event-id"><span>EVENT ID</span><code title={item.id}>{item.id}</code></div>
          </>
        ) : <div className="empty"><p>This ticket is no longer in the recent feed.</p></div>}
      </div>
    </dialog>
  );
}

function AlertFeed({ alerts, onSelect, search, onSearch, range, onRange, status, onStatus, emptyMessage, total }) {
  const heading = alerts.length === 1 ? '1 ticket' : `${alerts.length} tickets`;
  return (
    <section className="panel feed" aria-label="Alert feed">
      <div className="panel-heading">
        <div><h2>Ticket queue</h2><p>{heading}{total !== alerts.length && ` of ${total} recent`}</p></div>
        <div className="filters">
          <label className="search"><Icon name="magnifying-glass" />
            <input aria-label="Search alerts" placeholder="Search alerts…" type="search"
              value={search} onChange={(event) => onSearch(event.target.value)} />
          </label>
          <label className="range">
            <select id="ticket-queue-status" aria-label="Ticket status filter" value={status} onChange={(event) => onStatus(event.target.value)}>
              <option value="active">Active tickets</option>
              {Object.entries(ticketStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <Icon name="caret-down" />
          </label>
          <label className="range"><Icon name="calendar-blank" />
            <select aria-label="Date range" value={range} onChange={(event) => onRange(event.target.value)}>
              {['all', '1', '7', '30'].map((key) => <option key={key} value={key}>{ranges[key]}</option>)}
            </select>
            <Icon name="caret-down" />
          </label>
        </div>
      </div>
      {alerts.length ? (
        <table>
          <thead><tr><th scope="col">Alert</th><th scope="col">Device</th><th scope="col">Detected</th><th scope="col">Ticket status</th></tr></thead>
          <tbody>
            {alerts.map((item) => {
              const detected = parseDate(item.detected_at);
              const type = sources[item.source] ?? unknownSource;
              return (
                <tr key={item.id} onClick={() => onSelect(item.id)}>
                  <th scope="row">
                    <button type="button" className="row-alert" aria-haspopup="dialog">
                      <span className={`icon-box ${type.color}`}><Icon name={type.icon} /></span>
                      <span><strong>{title(item.label)}</strong><small>{type.singular}{item.synthetic ? ' · Demo' : ''}</small></span>
                    </button>
                  </th>
                  <td><span className="device-tag">{item.device_id}</span></td>
                  <td>{detected ? <time dateTime={item.detected_at}>{clockFormat.format(detected)}
                    <small>{dateFormat.format(detected)}</small></time> : 'Unavailable'}</td>
                  <td><Status value={item.ticket_status} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <div className="empty"><span className="icon-box green"><Icon name="bell" /></span>
        <h3>{emptyMessage[0]}</h3><p>{emptyMessage[1]}</p></div>}
      {alerts.length > 0 && <footer><Icon name="list-bullets" /> Showing {heading.toLowerCase()} · Newest first</footer>}
    </section>
  );
}

function App() {
  const { feed, networkError, refreshing, refresh } = useAlerts();
  const [source, setSource] = useState('all');
  const [search, setSearch] = useState('');
  const [range, setRange] = useState('all');
  const [status, setStatus] = useState('active');
  const [selection, setSelection] = useState(null);
  const [savedTickets, setSavedTickets] = useState({});
  function applySavedStatus(ticket) {
    setSavedTickets((previous) => previous[ticket.id]?.ticket_version > ticket.ticket_version
      ? previous : { ...previous, [ticket.id]: ticket });
  }
  const rows = useMemo(() => (feed?.alerts ?? []).map((item) => {
    const saved = savedTickets[item.id];
    return saved?.ticket_version > item.ticket_version ? { ...item, ...saved } : item;
  }), [feed, savedTickets]);
  const activeRows = rows.filter((item) => item.ticket_status !== 'resolved');
  const offline = networkError || feed?.state === 'error';
  const demo = feed?.mode === 'demo';
  const visible = useMemo(() => {
    const query = search.trim().toLowerCase();
    const cutoff = range === 'all' ? -Infinity : Date.now() - Number(range) * 86_400_000;
    return rows.filter((item) => (source === 'all' || item.source === source)
      && (status === 'active' ? item.ticket_status !== 'resolved' : item.ticket_status === status)
      && (range === 'all' || Date.parse(item.detected_at) >= cutoff)
      && [item.label.replaceAll('_', ' '), item.device_id, item.sensor_id ?? '', item.location ?? '', item.status, item.id]
        .some((value) => value.toLowerCase().includes(query)));
  }, [rows, source, range, search, status]);
  const selected = rows.find((item) => item.id === selection);
  const queueTotal = status === 'resolved' ? rows.length - activeRows.length : activeRows.length;
  let empty = ['No alerts yet', 'Alerts from your devices will appear here once Firestore receives them.'];
  if (offline) empty = ['Alert feed unavailable', 'Check the dashboard server connection and try refreshing.'];
  else if (feed?.state !== 'ready') empty = ['Connecting to Firestore', 'Looking for recent alerts.'];
  else if (source !== 'all' || search.trim() || range !== 'all' || status !== 'active') empty = ['No matching tickets', 'Try changing your filters.'];
  else if (rows.length) empty = ['No active tickets', 'View resolved tickets using the status filter.'];

  return (
    <div className="layout">
      <Sidebar source={source} onSource={setSource} feed={feed} offline={offline} />
      <main>
        <header className="page-heading">
          <div>
            <h1>Live incident tickets</h1>
            <p>Review sound and scent detections from your BlockScope devices.</p>
          </div>
          <div className="header-actions">
            <span className={`feed-status ${offline ? 'offline' : demo ? 'demo' : feed?.state === 'ready' ? 'live' : ''}`}>
              <span />{offline ? 'Disconnected' : demo ? 'Demo data' : feed?.state === 'ready' ? 'Firestore live' : 'Connecting'}
            </span>
            <button type="button" className="refresh" onClick={refresh} disabled={refreshing}>
              <Icon name="arrows-clockwise" />{refreshing ? 'Refreshing' : 'Refresh'}
            </button>
          </div>
        </header>
        {offline && <div role="status" className="notice"><Icon name="warning-circle" />
          Firestore feed unavailable. {rows.length > 0 ? 'Showing the last retrieved alerts. ' : ''}
          {feed?.hint ?? 'Check the server log and Google Cloud credentials.'}</div>}
        <section className="metrics" aria-label="Recent alert counts">
          {Object.entries(sources).map(([key, item]) => {
            const total = key === 'all' ? activeRows.length : activeRows.filter((row) => row.source === key).length;
            const active = source === key;
            return <button type="button" key={key} className={`metric ${active ? 'metric-selected' : ''}`}
              aria-pressed={active} onClick={() => setSource(key)}>
              <span className={`icon-box ${item.color}`}><Icon name={key === 'all' ? 'bell' : item.icon} /></span>
              <span className="metric-label">{key === 'all' ? 'Active tickets' : item.label}</span>
              <strong>{feed?.updatedAt ? total : '–'}</strong>
              <small>{key === 'all' ? `Latest ${feed?.limit ?? 100} alerts` : key === 'acoustic' ? 'Microphone detections' : 'Air sensor detections'}</small>
            </button>;
          })}
        </section>
        <AlertFeed alerts={visible} onSelect={setSelection} search={search} onSearch={setSearch}
          range={range} onRange={setRange} status={status} onStatus={setStatus}
          emptyMessage={empty} total={queueTotal} />
        {selection && <AlertDetails item={selected} reportsEnabled={feed?.reportsEnabled} demo={demo}
          onClose={() => {
            setSelection(null);
            if (!visible.some((item) => item.id === selection)) {
              document.getElementById('ticket-queue-status')?.focus();
            }
          }} onStatusSaved={applySavedStatus} />}
      </main>
    </div>
  );
}

createRoot(document.getElementById('root')).render(<App />);
