import { External } from '../admin/Markdown'
import { siteName } from '../utils/text'
import { apiAddress } from './api'
import { PLUGIN_STEPS, addressText, beforeText, clean, dateText, fixesText, pagesText, stageText, thisWeek, titleText } from './words'

function Line({ pieces }) {
  return (
    <p className="lead">
      {pieces.map((piece, index) => (typeof piece === 'string' ? <span key={index}>{piece}</span> : <External key={index}>{clean(piece.external)}</External>))}
    </p>
  )
}

export function ThisWeek({ week, name }) {
  const view = thisWeek(week, name)
  return (
    <section className="panel" aria-label="This week">
      <h2>This week</h2>
      {view.state ? (
        <div className="chips">
          <span className={`chip ${view.state === 'Mentioned' ? 'chip-good' : ''}`}>{view.state}</span>
          {view.direction ? <span className={`chip ${view.direction === 'Up' ? 'chip-good' : view.direction === 'Down' ? 'chip-bad' : ''}`}>{view.direction}</span> : null}
        </div>
      ) : null}
      {view.lines.map((pieces, index) => (
        <Line key={index} pieces={pieces} />
      ))}
    </section>
  )
}

/** The four things a customer needs to know about a fix ticket, in the same order every time. The code is not here. */
export function TicketFacts({ ticket }) {
  return (
    <dl className="ticket-facts">
      <dt>Page</dt>
      <dd>
        <External>{addressText(ticket.page)}</External>
      </dd>
      <dt>What changes</dt>
      <dd>
        {ticket.what_changes}
        {ticket.proposal ? (
          <span className="task-meta">
            The new description: <External>{clean(ticket.proposal)}</External>
          </span>
        ) : null}
      </dd>
      <dt>Why</dt>
      <dd>{ticket.why}</dd>
      <dt>Before</dt>
      <dd>{beforeText(ticket.before)}</dd>
    </dl>
  )
}

export function Waiting({ waiting, withUs, onOpen }) {
  return (
    <section className="panel" aria-label="Waiting for you">
      <h2>Waiting for you</h2>
      {waiting.length === 0 ? (
        <p className="empty">Nothing is waiting for you. We will tell you when a new draft is ready.</p>
      ) : (
        <ul className="task-list">
          {waiting.map((item) => (
            <li key={item.id} className={`task-row ${item.ticket ? 'ticket-row' : ''}`}>
              <div>
                <span className="task-title">{item.ticket ? item.title : <External>{clean(item.title)}</External>}</span>
                {item.ticket ? (
                  <>
                    <TicketFacts ticket={item.ticket} />
                    {stageText(item.ticket) ? <span className="task-meta">{stageText(item.ticket)}</span> : null}
                  </>
                ) : item.description ? (
                  <span className="task-meta">
                    <External>{clean(item.description)}</External>
                  </span>
                ) : null}
              </div>
              <button type="button" className="button button-main" onClick={() => onOpen(item.id)}>
                {item.ticket?.stage === 'apply' ? 'Show me how' : item.ticket ? 'Look and decide' : 'Read and decide'}
              </button>
            </li>
          ))}
        </ul>
      )}
      {withUs.length > 0 ? (
        <>
          <h3>With our team</h3>
          <p className="hint">These are with us. We bring a draft back after we change it. We keep a fix here until we see it on your page.</p>
          <ul className="task-list">
            {withUs.map((item) => (
              <li key={item.id} className="task-row">
                <div>
                  <span className="task-title">{item.ticket ? item.title : <External>{clean(item.title)}</External>}</span>
                  {item.ticket ? (
                    <>
                      <TicketFacts ticket={item.ticket} />
                      <span className="task-meta">{stageText(item.ticket)}</span>
                    </>
                  ) : (
                    <span className="task-meta">
                      You asked: <External>{clean(item.reason)}</External>
                    </span>
                  )}
                </div>
                <button type="button" className="link-button" onClick={() => onOpen(item.id)}>
                  Look at it
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  )
}

function Fixes({ fixes }) {
  if (!fixes || fixes.count === 0) return null
  return (
    <div>
      <h3>Fixes on your website</h3>
      <p className="big-number">{fixesText(fixes.count)}</p>
      {fixes.items.map((item) => (
        <div key={item.id} className="fix-row">
          <span className="task-title">{item.title}</span>
          <dl className="ticket-facts">
            <dt>Page</dt>
            <dd>
              <External>{addressText(item.page)}</External>
            </dd>
            <dt>Before</dt>
            <dd>{beforeText({ summary: item.before, checked_at: item.before_at })}</dd>
            <dt>After</dt>
            <dd>
              {item.after} We looked on {dateText(item.verified_at)}.
            </dd>
          </dl>
          <p className="task-meta">
            Approved by <External>{item.approved_by}</External>.
          </p>
        </div>
      ))}
    </div>
  )
}

export function Delivered({ delivered }) {
  return (
    <section className="panel" aria-label="Delivered">
      <h2>Delivered</h2>
      <p className="big-number">{pagesText(delivered.count)}</p>
      {delivered.count === 0 && delivered.fixes?.count > 0 ? null : delivered.count === 0 ? (
        <p className="empty">Nothing has been delivered yet. Each page we publish for you will be listed here, with proof.</p>
      ) : (
        delivered.months.map((month) => (
          <div key={month.month}>
            <h3>{month.label}</h3>
            {month.items.map((item) => (
              <div key={item.id} className="delivered-row">
                <a href={item.link} target="_blank" rel="noreferrer noopener">
                  <External>{titleText(item.title, item.link)}</External>
                </a>
                <p className="task-meta">
                  Live on <External>{siteName(item.link)}</External> since {dateText(item.published_at)}. Approved by <External>{item.approved_by}</External>.
                </p>
              </div>
            ))}
          </div>
        ))
      )}
      <Fixes fixes={delivered.fixes} />
    </section>
  )
}

/** Where the customer gets the WordPress plugin. It lets us apply an approved change for them. */
export function Settings({ pluginUrl }) {
  if (!pluginUrl) return null
  return (
    <section className="panel" aria-label="Settings">
      <h2>Settings</h2>
      <h3>Your WordPress site</h3>
      <p className="hint">If your website runs on WordPress, our plugin lets us make the changes you approve. We only change what you approved.</p>
      <ol className="plain-list">
        {PLUGIN_STEPS.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      <a className="button" href={apiAddress(pluginUrl)} download>
        Download the plugin
      </a>
    </section>
  )
}

export default function Home({ home, onOpen }) {
  return (
    <>
      <ThisWeek week={home.this_week} name={home.company.name} />
      <Waiting waiting={home.waiting} withUs={home.with_us} onOpen={onOpen} />
      <Delivered delivered={home.delivered} />
      <Settings pluginUrl={home.plugin_url} />
    </>
  )
}
