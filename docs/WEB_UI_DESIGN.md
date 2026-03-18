# MinerU Web UI Design

## Product Goal
Replace the original MinerU web page with a task-centered interface that supports:
- creating conversion tasks
- uploading one or more PDFs per task
- automatic task start after upload
- visible task progress
- result preview
- ZIP download per task
- per-file result browsing inside a batch task

## Core Concepts

### Batch Task
A batch task is a single conversion job created by the user. It may contain one or many PDF files.

### File Item
Each PDF inside the batch task is shown as a file item in the UI. Its result is stored under one folder in the task output.

## Information Architecture

### Main Page
One page with three main regions:
- top command bar
- left task list
- right task detail panel

### Top Command Bar
- create task
- quick batch upload
- refresh
- task filter
- one-click download for the current task

### Left Task List
Each task card shows:
- task name
- backend
- output level
- created time
- number of files
- completed files / total files
- current stage
- overall progress bar

### Right Task Detail
Tabs:
- `Files`
- `Preview`
- `Downloads`

## Main Flows

### Create Task
Form fields:
- task name
- backend: `pipeline` or `hybrid-auto-engine`
- language
- parse method
- formula enable
- table enable
- output level:
  - `Standard`: md + related images
  - `Complete`: standard output + middle/model/content JSON
- drag and drop upload area

Behavior:
- multiple PDF selection is supported
- upload starts after confirmation
- task starts automatically after upload completes

### Task Progress
Progress is shown at two levels:
- task level:
  - queued
  - uploading
  - running
  - finalizing
  - done
  - error
- file level:
  - pending
  - running
  - done
  - error

The backend should expose:
- total file count
- completed file count
- current file name
- current file index

### Preview
Preview focuses on the selected PDF inside the task.

Preview modes:
- markdown
- middle json
- model json
- content json
- images

Behavior:
- markdown uses rendered preview with raw toggle
- JSON uses formatted code view
- images use gallery view

### Download
Download options:
- single task zip
- single file result files
- individual asset download from the file tree

ZIP structure:

```text
task-name/
  pdf-a/
    pdf-a.md
    pdf-a_middle.json
    pdf-a_model.json
    pdf-a_content_list.json
    images/
  pdf-b/
    ...
```

## Technical Notes
- Frontend talks to the FastAPI service through `/api`.
- Task state is polled.
- Recent tasks are mirrored to `localStorage` for quick recovery after refresh.
- The UI should work even when only task-level stage is available, but it should prefer file-level progress when present.

## Visual Direction
- desktop-first workspace with good mobile fallback
- strong typography and dense operational layout
- warm neutral background with industrial accent colors
- avoid generic cards-only SaaS look
