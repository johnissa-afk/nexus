import { Plus, ShieldCheck } from 'lucide-react'

import {
  ACTION_OPTIONS, CRON_PRESETS, INTERVALS, TEMPLATES, WEEKDAYS, toInputValue
} from './shared'

export default function CreateAutomationForm({
  form, setForm, busy, automations, editingId, createAutomation, applyTemplate,
  timezone
}) {
  return (
        <form className="automation-form" onSubmit={createAutomation}>
          <div className="automation-form-head">
            <div>
              <span className="eyebrow">NEW AUTOMATION</span>
              <h3><Plus size={15} /> Schedule a task</h3>
            </div>
          </div>

          <label>TEMPLATES</label>
          <div className="automation-templates">
            {TEMPLATES.map(template => (
              <button
                key={template.key}
                type="button"
                className="template-chip"
                title={template.description}
                onClick={() => applyTemplate(template)}
              >
                {template.name}
              </button>
            ))}
          </div>
          <p className="muted">
            Templates only fill in the form. Review it, authorize it, then save.
          </p>

          <label htmlFor="automation-name">NAME</label>
          <input
            id="automation-name"
            type="text"
            value={form.name}
            maxLength={80}
            placeholder="Morning system report"
            onChange={event =>
              setForm(prev => ({ ...prev, name: event.target.value }))}
          />

          <label htmlFor="automation-action">ACTION</label>
          <select
            id="automation-action"
            value={form.action}
            onChange={event =>
              setForm(prev => ({ ...prev, action: event.target.value }))}
          >
            {ACTION_OPTIONS.map(option => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>

          {form.action === 'chat' && (
            <>
              <label htmlFor="automation-provider">AI ENGINE</label>
              <select
                id="automation-provider"
                value={form.provider}
                onChange={event =>
                  setForm(prev => ({ ...prev, provider: event.target.value }))}
              >
                <option value="ollama">Ollama · Local</option>
                <option value="gemini">Gemini · Cloud</option>
                <option value="openai">OpenAI · Cloud</option>
              </select>

              <label htmlFor="automation-prompt">PROMPT</label>
              <textarea
                id="automation-prompt"
                rows={3}
                maxLength={4000}
                value={form.prompt}
                placeholder="Summarize the local system state in two sentences."
                onChange={event =>
                  setForm(prev => ({ ...prev, prompt: event.target.value }))}
              />
            </>
          )}

          {form.action === 'qa_scan' && (
            <>
              <label htmlFor="automation-target">TARGET URL</label>
              <input
                id="automation-target"
                type="text"
                maxLength={500}
                value={form.target}
                placeholder="https://your-site.example"
                onChange={event =>
                  setForm(prev => ({ ...prev, target: event.target.value }))}
              />
              <p className="muted">
                Only scan a site you own or are authorized to test. QA scans
                stay passive and never attack the target.
              </p>
            </>
          )}

          <label>SCHEDULE</label>
          <div className="interval-presets">
            <button
              type="button"
              className={form.schedule_type === 'interval' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'interval' }))}
            >
              Every N minutes
            </button>
            <button
              type="button"
              className={form.schedule_type === 'time' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'time' }))}
            >
              At a set time
            </button>
            <button
              type="button"
              className={form.schedule_type === 'once' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'once' }))}
            >
              Once at a date &amp; time
            </button>
            <button
              type="button"
              className={form.schedule_type === 'cron' ? 'preset active' : 'preset'}
              onClick={() => setForm(prev => ({ ...prev, schedule_type: 'cron' }))}
            >
              Cron expression
            </button>
          </div>

          {form.schedule_type === 'interval' ? (
            <>
              <div className="interval-row">
                <input
                  id="automation-interval"
                  type="number"
                  min="1"
                  max="10080"
                  value={form.interval_minutes}
                  onChange={event =>
                    setForm(prev => ({
                      ...prev,
                      interval_minutes: event.target.value
                    }))}
                />
                <span className="muted">minutes</span>
              </div>
              <div className="interval-presets">
                {INTERVALS.map(preset => (
                  <button
                    key={preset.value}
                    type="button"
                    className={
                      Number(form.interval_minutes) === preset.value
                        ? 'preset active'
                        : 'preset'
                    }
                    onClick={() =>
                      setForm(prev => ({
                        ...prev,
                        interval_minutes: preset.value
                      }))}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </>
          ) : form.schedule_type === 'time' ? (
            <>
              <div className="interval-row">
                <input
                  id="automation-time"
                  type="time"
                  value={form.time_of_day}
                  onChange={event =>
                    setForm(prev => ({ ...prev, time_of_day: event.target.value }))}
                />
                <span className="muted">{timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}</span>
              </div>
              <div className="interval-presets">
                {WEEKDAYS.map((label, day) => (
                  <button
                    key={label}
                    type="button"
                    className={form.days_of_week.includes(day) ? 'preset active' : 'preset'}
                    onClick={() =>
                      setForm(prev => ({
                        ...prev,
                        days_of_week: prev.days_of_week.includes(day)
                          ? prev.days_of_week.filter(item => item !== day)
                          : [...prev.days_of_week, day].sort()
                      }))}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <p className="muted">
                Runs within 15 minutes of the set time still fire; if NEXUS was off longer than that, the run is skipped and logged instead of running late.
              </p>
            </>
          ) : form.schedule_type === 'cron' ? (
            <>
              <div className="interval-row">
                <input
                  id="automation-cron"
                  aria-label="CRON EXPRESSION"
                  type="text"
                  spellCheck="false"
                  placeholder="0 9 1 * *"
                  value={form.cron_expression}
                  onChange={event =>
                    setForm(prev => ({
                      ...prev,
                      cron_expression: event.target.value
                    }))}
                />
                <span className="muted">
                  {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                </span>
              </div>
              <div className="interval-presets">
                {CRON_PRESETS.map(preset => (
                  <button
                    key={preset.value}
                    type="button"
                    className={
                      form.cron_expression.trim() === preset.value
                        ? 'preset active'
                        : 'preset'
                    }
                    onClick={() =>
                      setForm(prev => ({
                        ...prev,
                        cron_expression: preset.value
                      }))}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
              <p className="muted">
                Five fields: minute hour day-of-month month weekday
                (weekday 0 or 7 is Sunday; <code>*</code> means any). Local time;
                runs missed by more than 15 minutes are skipped and logged.
              </p>
            </>
          ) : (
            <>
              <div className="interval-row">
                <input
                  id="automation-run-at"
                  type="datetime-local"
                  value={form.run_at}
                  min={toInputValue(new Date())}
                  onChange={event =>
                    setForm(prev => ({ ...prev, run_at: event.target.value }))}
                />
                <span className="muted">
                  {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                </span>
              </div>
              <p className="muted">
                Fires once at this local time, then pauses itself. If NEXUS was
                off for more than 15 minutes past the time, the job is skipped
                and paused instead of running late.
              </p>
            </>
          )}

          <label htmlFor="automation-chain">AFTER SUCCESS, RUN (OPTIONAL)</label>
          <select
            id="automation-chain"
            value={form.then_automation_id}
            onChange={event =>
              setForm(prev => ({ ...prev, then_automation_id: event.target.value }))}
          >
            <option value="">Nothing — stop after this job</option>
            {automations
              .filter(item => item.id !== editingId)
              .map(item => (
                <option key={item.id} value={item.id}>
                  {item.name}
                  {item.authorized ? '' : ' (draft)'}
                </option>
              ))}
          </select>
          <p className="muted">
            Chaining only runs the next job when this one succeeds. Each chained
            job must already be authorized, and loops are rejected.
          </p>

          <label htmlFor="automation-max-retries">ON FAILURE, RETRY</label>
          <select
            id="automation-max-retries"
            value={form.max_retries}
            onChange={event =>
              setForm(prev => ({ ...prev, max_retries: event.target.value }))}
          >
            <option value={0}>No automatic retries</option>
            <option value={1}>1 retry — after 1 minute</option>
            <option value={2}>2 retries — after 1 min, then 5 min</option>
            <option value={3}>3 retries — after 1 min, 5 min, then 15 min</option>
          </select>
          <p className="muted">
            Automatic retries apply only to failed runs, never skipped or
            interrupted ones. After the last retry fails, NEXUS notifies you
            through the enabled notification channels.
          </p>

          <label className="authorize">
            <input
              type="checkbox"
              checked={form.notify_recovery}
              onChange={event =>
                setForm(prev => ({
                  ...prev,
                  notify_recovery: event.target.checked
                }))}
            />
            <span>
              <b>Send a recovery notice when a later run succeeds.</b>
              <small>
                Sent once after the final failure has been reported, using your
                notification switches and quiet hours.
              </small>
            </span>
          </label>

          <label className="authorize">
            <input
              type="checkbox"
              checked={form.authorized}
              onChange={event =>
                setForm(prev => ({
                  ...prev,
                  authorized: event.target.checked
                }))}
            />
            <span>
              <b>I authorize this automation.</b>
              <small>
                It may run on its schedule and use the selected AI engine.
                Leave unchecked to save it as a disabled draft.
              </small>
            </span>
          </label>

          <button
            type="submit"
            className="primary-btn"
            disabled={busy.create}
          >
            <ShieldCheck size={14} />
            {busy.create
              ? 'SAVING...'
              : form.authorized ? 'CREATE & ENABLE' : 'SAVE DRAFT'}
          </button>

          <p className="form-note">
            Only allowlisted actions exist: system reports, AI prompts,
            security scans, QA scans, local backups, and trading digests.
            NEXUS cannot run shell commands or change files from here.
          </p>
        </form>
  )
}
