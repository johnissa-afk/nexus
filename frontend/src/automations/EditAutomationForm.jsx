import { Pencil, ShieldCheck, TriangleAlert } from 'lucide-react'

import { ACTION_OPTIONS, CRON_PRESETS, WEEKDAYS } from './shared'

export default function EditAutomationForm({
  automation, editForm, setEditForm, editError, isBusy, automations,
  cancelEdit, saveEdit, timezone
}) {
  return (
                  <form
                    className="automation-form automation-edit"
                    onSubmit={event => saveEdit(event, automation)}
                  >
                    <div className="automation-form-head">
                      <div>
                        <span className="eyebrow">
                          <Pencil size={11} /> EDIT AUTOMATION
                        </span>
                        <h3>{automation.name}</h3>
                      </div>
                    </div>

                    <label htmlFor={`edit-name-${automation.id}`}>NAME</label>
                    <input
                      id={`edit-name-${automation.id}`}
                      type="text"
                      value={editForm.name}
                      maxLength={80}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          name: event.target.value
                        }))}
                    />

                    <label htmlFor={`edit-action-${automation.id}`}>ACTION</label>
                    <select
                      id={`edit-action-${automation.id}`}
                      value={editForm.action}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          action: event.target.value
                        }))}
                    >
                      {ACTION_OPTIONS.map(option => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>

                    {editForm.action === 'chat' && (
                      <>
                        <label htmlFor={`edit-provider-${automation.id}`}>AI ENGINE</label>
                        <select
                          id={`edit-provider-${automation.id}`}
                          value={editForm.provider}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              provider: event.target.value
                            }))}
                        >
                          <option value="ollama">Ollama · Local</option>
                          <option value="gemini">Gemini · Cloud</option>
                          <option value="openai">OpenAI · Cloud</option>
                        </select>

                        <label htmlFor={`edit-prompt-${automation.id}`}>PROMPT</label>
                        <textarea
                          id={`edit-prompt-${automation.id}`}
                          rows={3}
                          maxLength={4000}
                          value={editForm.prompt}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              prompt: event.target.value
                            }))}
                        />
                      </>
                    )}

                    {editForm.action === 'qa_scan' && (
                      <>
                        <label htmlFor={`edit-target-${automation.id}`}>
                          TARGET URL
                        </label>
                        <input
                          id={`edit-target-${automation.id}`}
                          type="text"
                          maxLength={500}
                          value={editForm.target}
                          placeholder="https://your-site.example"
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              target: event.target.value
                            }))}
                        />
                        <p className="muted">
                          Only scan a site you own or are authorized to test.
                        </p>
                      </>
                    )}

                    <label>SCHEDULE</label>
                    <div className="interval-presets">
                      <button
                        type="button"
                        className={editForm.schedule_type === 'interval' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'interval'
                          }))}
                      >
                        Every N minutes
                      </button>
                      <button
                        type="button"
                        className={editForm.schedule_type === 'time' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'time'
                          }))}
                      >
                        At a set time
                      </button>
                      <button
                        type="button"
                        className={editForm.schedule_type === 'once' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'once'
                          }))}
                      >
                        Once at a date &amp; time
                      </button>
                      <button
                        type="button"
                        className={editForm.schedule_type === 'cron' ? 'preset active' : 'preset'}
                        onClick={() =>
                          setEditForm(prev => ({
                            ...prev,
                            schedule_type: 'cron'
                          }))}
                      >
                        Cron expression
                      </button>
                    </div>

                    {editForm.schedule_type === 'interval' ? (
                      <div className="interval-row">
                        <input
                          type="number"
                          min="1"
                          max="10080"
                          value={editForm.interval_minutes}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              interval_minutes: event.target.value
                            }))}
                        />
                        <span className="muted">minutes</span>
                      </div>
                    ) : editForm.schedule_type === 'time' ? (
                      <>
                        <div className="interval-row">
                          <input
                            type="time"
                            value={editForm.time_of_day}
                            onChange={event =>
                              setEditForm(prev => ({
                                ...prev,
                                time_of_day: event.target.value
                              }))}
                          />
                          <span className="muted">
                            {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                          </span>
                        </div>
                        <div className="interval-presets">
                          {WEEKDAYS.map((label, day) => (
                            <button
                              key={label}
                              type="button"
                              className={editForm.days_of_week.includes(day) ? 'preset active' : 'preset'}
                              onClick={() =>
                                setEditForm(prev => ({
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
                      </>
                    ) : editForm.schedule_type === 'cron' ? (
                      <>
                        <div className="interval-row">
                          <input
                            aria-label="CRON EXPRESSION"
                            type="text"
                            spellCheck="false"
                            placeholder="0 9 1 * *"
                            value={editForm.cron_expression}
                            onChange={event =>
                              setEditForm(prev => ({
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
                                editForm.cron_expression.trim() === preset.value
                                  ? 'preset active'
                                  : 'preset'
                              }
                              onClick={() =>
                                setEditForm(prev => ({
                                  ...prev,
                                  cron_expression: preset.value
                                }))}
                            >
                              {preset.label}
                            </button>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="interval-row">
                        <input
                          type="datetime-local"
                          value={editForm.run_at}
                          onChange={event =>
                            setEditForm(prev => ({
                              ...prev,
                              run_at: event.target.value
                            }))}
                        />
                        <span className="muted">
                          {timezone ? `${timezone} (this PC's clock)` : "this PC's clock"}
                        </span>
                      </div>
                    )}

                    <label htmlFor="automation-chain-edit">
                      AFTER SUCCESS, RUN (OPTIONAL)
                    </label>
                    <select
                      id="automation-chain-edit"
                      value={editForm.then_automation_id}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          then_automation_id: event.target.value
                        }))}
                    >
                      <option value="">Nothing — stop after this job</option>
                      {automations
                        .filter(item => item.id !== automation.id)
                        .map(item => (
                          <option key={item.id} value={item.id}>
                            {item.name}
                            {item.authorized ? '' : ' (draft)'}
                          </option>
                        ))}
                    </select>

                    <label htmlFor={`edit-max-retries-${automation.id}`}>
                      ON FAILURE, RETRY
                    </label>
                    <select
                      id={`edit-max-retries-${automation.id}`}
                      value={editForm.max_retries}
                      onChange={event =>
                        setEditForm(prev => ({
                          ...prev,
                          max_retries: event.target.value
                        }))}
                    >
                      <option value={0}>No automatic retries</option>
                      <option value={1}>1 retry — after 1 minute</option>
                      <option value={2}>2 retries — after 1 min, then 5 min</option>
                      <option value={3}>3 retries — after 1 min, 5 min, then 15 min</option>
                    </select>
                    <p className="muted">
                      Failed runs retry automatically; skipped and interrupted
                      runs do not. The final failure sends a notification.
                    </p>

                    <label className="authorize">
                      <input
                        type="checkbox"
                        checked={editForm.notify_recovery}
                        onChange={event =>
                          setEditForm(prev => ({
                            ...prev,
                            notify_recovery: event.target.checked
                          }))}
                      />
                      <span>
                        <b>Send a recovery notice when a later run succeeds.</b>
                        <small>
                          Sent once after the final failure has been reported.
                        </small>
                      </span>
                    </label>

                    <label className="authorize">
                      <input
                        type="checkbox"
                        checked={editForm.authorized}
                        onChange={event =>
                          setEditForm(prev => ({
                            ...prev,
                            authorized: event.target.checked
                          }))}
                      />
                      <span>
                        <b>I authorize this automation.</b>
                        <small>
                          It may run on its schedule and use the selected AI
                          engine. Unchecking disables it.
                        </small>
                      </span>
                    </label>

                    {editError && (
                      <p className="automation-error red">
                        <TriangleAlert size={12} /> {editError}
                      </p>
                    )}

                    <div className="automation-actions">
                      <button
                        type="submit"
                        className="primary-btn"
                        disabled={isBusy}
                      >
                        <ShieldCheck size={14} />
                        {isBusy ? 'SAVING...' : 'SAVE CHANGES'}
                      </button>
                      <button
                        type="button"
                        className="ghost-btn"
                        onClick={cancelEdit}
                        disabled={isBusy}
                      >
                        CANCEL
                      </button>
                    </div>
                  </form>
  )
}
