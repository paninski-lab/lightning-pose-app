# Changelog

All notable changes to Lightning Pose App are documented here. Version format is `X.Y.Z.W`: `X.Y.Z` is the lightning-pose version this app release is built for; `W` is this app's increment for that LP version, starting at `0`.

This file is the full record. A GitHub Release's description is the shorter summary in `docs/releases/X.Y.Z.W.md`, which links to the matching `### [X.Y.Z.W]` section here. A `### [X.Y.Z.W.devN]` heading is work that is not released yet. The release that publishes it renames that heading to `### [X.Y.Z.W] — YYYY-MM-DD`.

## 📝 Release Notes

### [2.5.0.2] — 2026-12-18

Built for Lightning Pose 2.5.0, like 2.5.0.1.

* **Project home: an Import videos card in every project, with a picture that matches the other cards.** (#256) The project home now has an **Import videos** card in regular projects too, between Labeler and Models. It opens the same Import session dialog as the File Manager and the Viewer (local files or server files), so videos are added the same way (checked by hand: a server file imported from the card into a regular project landed in its `videos/` folder). In an inference-only project the card was a dark grey box with a small icon, larger than the other cards and lower than them; in both kinds of project it now shows a folder with a play symbol, drawn in the same style as the other cards (light grey square, blue circle, white shapes), at the same size, with the titles in one row. A regular project's five cards fit one row on a wide screen.
  Tests: `project-home-page.component.spec.ts` "a regular project has the Labeler and Import videos, which opens the video import", "an inference-only project has Import videos in place of the Labeler" (card order, and the import dialog opens), "in a regular project, Import videos has its own picture, the same size as the other cards" and the same for an inference-only project.

### [2.5.0.1] — 2026-12-18

Built for Lightning Pose 2.5.0, like 2.5.0.0. Inference-only projects use the Mighty Mouse models that LP publishes from 2.5.0 on (Base and Small).

* **Jobs screen: see and stop what runs and waits on this machine.** (#250, #253) The header's GPU indicator is now a **Jobs** button (always shown, with a count of running and waiting jobs; bars while the GPU is held) that opens a new **Jobs** page. It lists every training run on this machine (from each project's `train_status.json`, so also ones another LPA server started) and every job this server runs: inference, transcoding, frame extraction and recommended settings, with project, model, inputs, state (running, waiting for the GPU, pending), when it started running (a job still waiting shows when it was queued) and progress where known. A job waiting for the GPU names the job that holds it. When another LPA server's inference holds the GPU, it shows as **Held by another server** with its process and start time, and Stop turned off: only that server can free the GPU. Jobs that finished since the server started (completed, failed, stopped; the last 20) are listed below. The page asks every 2 s; elsewhere the app asks every 5 s. A training run whose process is gone is not listed as running, nor a GPU holder whose process is gone. Listing reads only each model's `train_status.json`; a model's `config.yaml` is read only while it is pending or running, and again only when it changes, and requests within a second share one scan, so many finished models don't slow it down. A project whose model folder can't be read (for example a network share that dropped) is named in a warning, and the others are still listed. The app asks for the next list only after the last one has answered, so a slow answer is shown rather than dropped. Inference this server stopped, still letting go of the GPU, is not shown as another server's. A pre-trained model download lists itself the same way (`jobs.register`; see inference-only projects below).
  Tests: `tests/routes/test_jobs.py` (`test_pending_and_running_training_are_listed_and_a_dead_run_is_not`, `test_another_servers_gpu_job_shows_as_held_elsewhere_and_cannot_be_stopped` (and is no longer listed once its process is gone), `test_inference_waits_then_stop_from_jobs_screen_cancels_it`, `test_inference_progress_and_completion_show_on_the_jobs_screen`, `test_frame_extraction_is_listed_while_it_runs`, `test_a_failed_recommendation_is_listed_as_failed`, `test_finished_list_keeps_the_newest_twenty`, `test_gpu_task_file_names_its_process_and_start`, `test_finished_models_cost_no_config_reads`, `test_callers_within_a_second_share_one_scan`, `test_an_unreadable_project_is_reported_and_the_others_still_listed`, `test_this_servers_inference_holding_the_gpu_after_stop_is_still_ours`, `test_a_training_holder_not_listed_here_is_another_servers`, `test_a_job_starts_when_it_runs_not_when_it_was_asked_for`); `tests/test_train_scheduler_shutdown.py` now gives the real scheduler a GPU lock of its own (`LITPOSE_GPU_LOCK_PATH` / `LITPOSE_GPU_TASK_PATH`, default `/tmp`), so the suite doesn't contend with an LPA training on the same machine; `jobs-page.component.spec.ts` ("a waiting job shows when it was queued; a running one when it started", "a training row names Training once, and shows what else it is doing", "keeps the state badge on one line next to a long step message","says which projects' models could not be read", empty state, GPU and other jobs with progress, a waiting job names the holder, another server's job with Stop off, finished jobs, fast polling while open); `active-task-indicator.component.spec.ts` "is a Jobs link to the Jobs screen, even when nothing runs", "counts running and waiting jobs"; `active-task.service.spec.ts` (polls `listJobs` every 5 s, every 2 s while the Jobs page is open; "uses an answer slower than the poll period, and asks again only after it"; "a Stop during a list in flight lists again as soon as it returns"; the GPU holder is the active task); `jobs.spec.ts` (`describeGpuHolder`).
* **Stop training, inference and transcoding from the Jobs screen.** (#250, #253) Stop asks first, then:
  - **Training** (running or pending, started by any server on this machine): the model is marked `CANCELED` (shown as STOPPED in the model list) before its process tree is ended, so the scheduler does not record it as failed, and again after, in case LP's progress update wrote over it. A crop-and-zoom run's predict, crop and train steps end with it. The scheduler that ran it frees the GPU within a few seconds, and the next waiting job starts. The process is ended only if it still runs in the model's folder: when a live process has the run's PID but that can't be confirmed, Stop refuses, says so and writes nothing. A run that completes while Stop waits for it stays COMPLETED. Stopping a crop-and-zoom detector names, in the question, the pose models waiting for it, which then fail. A pending run is canceled under the project's scheduler lock, so it can't start at the same moment.
  - **Inference** started by this server: as Cancel in the Run inference dialog.
  - **Transcoding**: ffmpeg ends, the output written so far is removed, and the original video is kept. A Stop that arrives after ffmpeg finished keeps the finished video.
  Frame extraction and recommended settings are listed without Stop. The GPU task file (`/tmp/litpose_gpu_task.json`) gains `pid` and `startedAt`; nothing in a project changes on disk.
  Tests: `tests/routes/test_jobs.py` `test_stop_running_training_ends_its_process_tree_and_marks_it_canceled`, `test_stop_pending_training_cancels_it_before_it_starts`, `test_stop_refuses_and_writes_nothing_when_the_live_pid_is_not_the_run`, `test_a_run_that_completes_while_stop_waits_stays_completed`, `test_stop_while_a_scheduler_holds_the_project_lock_says_try_again`, `test_a_pending_run_launched_while_stop_waits_is_stopped_as_running`, `test_a_pose_model_waiting_on_a_detector_names_it`, `test_stopping_a_transcode_ends_ffmpeg_and_removes_its_output`, `test_a_stop_after_ffmpeg_finished_keeps_the_output`, `test_a_job_that_cannot_stop_refuses`; `tests/test_train_scheduler_shutdown.py` `test_stop_from_jobs_screen_ends_training_frees_the_gpu_and_keeps_it_canceled` (real scheduler: the GPU is freed and the run stays CANCELED after several scheduler polls); `jobs-page.component.spec.ts` "Stop asks first; confirming stops that job", "Keep running closes the question without stopping", "shows the server's reason when a Stop is refused", "stopping a detector names the crop-and-zoom models that will fail"; `active-task.service.spec.ts` "Stop asks the server to stop the job, then lists again"; `modelconf.spec.ts` "shows a run stopped from the Jobs screen as STOPPED, others as they are".
* **Run inference: the waiting message names what holds the GPU.** (#250, #253) It said "a training job is currently running" whatever held the GPU. It now says what does, for example "Waiting for GPU: inference for mouse-videos is running in another LPA server." (`mouse-videos` is the project), with a **See jobs** link to the Jobs screen.
  Tests: `run-model-inference-dialog.component.spec.ts` "while waiting for the GPU, names what holds it and links to the Jobs screen"; `jobs.spec.ts` `describeGpuHolder` (a listed holder by kind, model and project; another server's).
* **Inference-only projects: run Mighty Mouse on your videos with no labeling or training.** (#254, D-14) **New Project** has a third choice, **Inference only (pre-trained model)**. It opens the Create project dialog with a **Pre-trained model** tab first: pick the model (Mighty Mouse, the only one for now) and its size (Base, 345 MB, for an NVIDIA GPU; Small, 87 MB, for laptops), and accept its CC BY-NC 4.0 licence once per computer (recorded in `~/.lightning-pose/accepted_licenses.json`). The keypoints are filled in with Mighty Mouse's 42 names and locked, and the project is single view; you still enter the name and folders. **Create** writes `pretrained: mightymouse` into `project.yaml` (no migration; `schema_version` stays 1), adds the model folder `models/mightymouse-v14-base/` (a `pretrained.yaml` naming LP's published model) and starts the download with LP if the weights aren't in the Hugging Face cache yet. In such a project the Labeler is gone from the top bar and the project home (an old Labeler link says the project is inference only and points to Models), the project home has an **Import videos** card in its place, the File Manager has no label panels, and the Viewer has no **Extract frames** panel and no `a` (Add current frame) shortcut. The Models page has no **New model**: a **Pre-trained models** panel lists the family's sizes, which are in the project, an **Add** for the other (it downloads too), download progress, a plain download error with **Try again**, and **Confirm licence** on a computer where it was never accepted (a copied project). Run inference, model details and the Viewer work as for any model (checked by hand: Mighty Mouse Small on a 2 s IBL clip on a CPU, created, downloaded, run and shown in the Viewer from the UI); inference runs `litpose predict <published name> --output-dir <model folder>`, at 32 frames at a time on the GPU (the model is a ViT). The project card on the Projects page says **Inference only · Mighty Mouse**. Settings → Skeleton says bones show in the Viewer, not the Labeler (wording only, no test). A weights download is listed on the **Jobs** screen as a pre-trained model download while it runs (with the project it was added to, without Stop), then under Finished as completed, or failed with the reason. An inference-only project stays one: the server refuses training, EKS, importing other models, label files, frame extraction and label saves, a change of its keypoints or views, and setting or removing `pretrained`; a regular project can't become one. Its pre-trained models can't be renamed (their folder is named for the published model), and the File Manager has no **Add Model** or **Rename Selected** there. Create checks the model folder before writing anything, so a refused create leaves no project behind. Mighty Mouse is offered only in inference-only projects. The models a project can use come from one registry (`pretrained_families.py`: title, licence, keypoint names, sizes), so another pre-trained model is one new entry once LP publishes it; LP decides which sizes are offered (`hub.known_names`); a size it doesn't publish is greyed out with "Update Lightning Pose", and the create dialog then starts on one it does publish. The server checks the keypoint names in LP's downloaded `config.yaml` (read from the Hugging Face cache on each look, so it holds after a restart) against the registry; if they differ the Models page says so and inference skips that model with the reason. Saving Settings now keeps `project.yaml` keys this version doesn't know. An app older than this one opens an inference-only project as a regular one, and saving its Settings there drops `pretrained` (labels, videos and predictions are kept). This replaces the Mighty Mouse entry in New model from #249, which was reverted (#252); its LP helper, licence, download, inference and batch-size code is reused.
  Tests: `tests/routes/test_pretrained.py` `test_create_writes_the_family_its_keypoints_and_the_model_and_starts_the_download`, `test_create_with_the_model_downloaded_already_downloads_nothing`, `test_create_needs_the_licence_and_writes_nothing_without_it`, `test_create_refuses_other_keypoints_views_or_an_unknown_model`, `test_a_regular_project_is_created_as_before`, `test_an_inference_only_project_stays_one_and_keeps_its_keypoints`, `test_a_regular_project_cannot_become_inference_only`, `test_saving_settings_keeps_project_yaml_keys_this_app_does_not_know`, `test_an_inference_only_project_trains_nothing_and_has_no_eks`, `test_pretrained_models_are_added_only_to_an_inference_only_project`, `test_a_project_lists_only_its_family`, `test_a_download_whose_keypoints_differ_from_the_registry_says_so`, `test_mismatched_keypoints_are_found_again_after_a_restart_and_block_inference`, `test_a_pretrained_model_cannot_be_renamed`, `test_an_inference_only_project_takes_no_other_models_and_no_label_data`, `test_create_refused_for_a_taken_model_folder_leaves_no_project`, `test_output_dir_is_absolute_for_a_project_with_a_relative_data_dir`, `test_the_weights_download_is_a_job_on_the_jobs_screen`, `test_a_failed_download_is_a_failed_job_that_says_why`, `test_mighty_mouse_keypoints_are_lp_2_5_0_s_42_names`, `test_registry_offers_mighty_mouse_base_then_small_with_its_keypoints`, `test_add_writes_only_pretrained_yaml_and_lists_it` (and starts the download), `test_listprojects_counts_pretrained_models_and_names_the_family`, plus #249's licence, download, LP-ask, inference and shutdown tests; `project-settings.component.spec.ts` "opens on the pre-trained model tab with base chosen and Next waiting for the licence", "needs no licence tick when it was accepted on this computer", "fills in the model's keypoints and locks them and the views", "creates the project with the chosen size, its keypoints, one view and the licence", "keeps an existing inference-only project's keypoints and views locked in Settings", "chooses Small and says why Base is greyed out when Lightning Pose publishes only Small"; `model-files-panel.component.spec.ts` "an inference-only project can neither add models nor rename its pre-trained ones"; `models-list.component.spec.ts` "offers no Rename for a pre-trained model, whose folder is named for it"; `home-page.component.spec.ts` "New Project offers an inference-only project, which opens the create dialog for it", "an inference-only project card names its model and has no Labels count"; `app.component.spec.ts` "has no Labeler in an inference-only project, and says what the project is"; `labeler-page.component.spec.ts` "says the project is inference only, points to Models, and loads no label files"; `project-home-page.component.spec.ts` "an inference-only project has Import videos in place of the Labeler"; `file-manager-page.component.spec.ts` "an inference-only project has no label panels"; `video-player-controls.component.spec.ts` "has no a shortcut or its help line when frames cannot be extracted (inference only)"; `models-page.component.spec.ts` "an inference-only project offers its pre-trained models and no New model"; `pretrained-models-panel.component.spec.ts` (Add, licence first, "says to update Lightning Pose for a size it does not publish", a failed download and Try again, looking again while a download runs); `model-detail.component.spec.ts` (a pre-trained model's details).
* **Inference finds `litpose` when the app's environment isn't activated, and says when steps failed.** (#254) Inference and training ran `litpose` from PATH only, so an app started by its environment's full path (without `conda activate`) had every predict step fail with "No such file or directory: 'litpose'"; they now also look beside the app's Python (`bin/`, or `Scripts\` on Windows). The Run inference dialog showed **Inference completed** even when steps had failed; it now says "Inference finished with errors" and names them.
  Tests: `tests/test_litpose_cli.py` `test_litpose_beside_this_python_is_found_when_path_lacks_it`, `test_litpose_on_path_comes_first`, `test_not_found_anywhere_stays_plain_litpose`; `run-model-inference-dialog.component.spec.ts` "says which steps failed when the task finished with errors".
* **Cancelling inference stops `litpose predict`.** (#223, #247) Cancel stopped only the helper that runs `litpose predict`, so the prediction kept running with no parent and kept using memory. Cancel now stops the helper and every process it started, on Linux, macOS and Windows. A helper that has already exited is left alone, so a process that got its PID is never stopped.
  Tests: `tests/routes/test_inference_cancel.py` `test_cancel_stops_the_predict_child` (the predict child is gone after cancel, and the task is CANCELLED; fails on the old code), `test_cancel_leaves_alone_a_process_that_reused_the_helpers_pid`.
* **Stopping the server stops the training and inference it started, and an interrupted run says why.** (#217, #247) Stopping only the server process (for example `kill <pid>`, which sends SIGTERM) left the train scheduler and `litpose train` running, and the leftover scheduler kept starting PENDING models. The server now stops running inference and the scheduler when it shuts down; the scheduler stops its training on SIGTERM, SIGHUP (terminal closed) or Ctrl-C and marks the run FAILED with "Training was stopped because Lightning Pose App shut down.", also when the server's own stop signal arrives while it is still waiting for training to exit. A run still marked as training when the app starts, whose process is gone (for example after the computer restarted), is marked FAILED with a reason instead of no reason. The reason shows on the model's page; how far training got is kept. A status file left half-written by an interrupted save no longer blocks later saves. While the app runs from `honcho` with reload, a reload now also stops training.
  Tests: `tests/test_train_scheduler_shutdown.py` `test_sigterm_to_scheduler_stops_training_and_records_why`, `test_server_shutdown_stops_scheduler_training_and_inference`, `test_ctrl_c_then_server_sigterm_still_records_why`, `test_run_left_running_is_marked_failed_with_a_reason_on_next_start` (with a leftover `train_status.tmp`; keeps pid and progress) (all fail on the old code).
* **Inference without CUDA no longer starts at 96 frames, and Run inference has a "Frames at a time" setting.** (#224, #247) Inference read 96 frames at a time (LP's config default, or a size cached for another model with the same backbone) and made a smaller try only after "CUDA out of memory", which never happens on a CPU. On a Mac it could swap for many minutes without progress. Run inference now has **Frames at a time**, filled in automatically: 8 without CUDA (LP runs on the CPU then, macOS included), and with CUDA the size that last worked for that model on this computer, else 96. With several models selected, it shows the smallest of their values, and a note under it says that, left as is, each model starts from its own value, while a number you type is used for all of them (the note is wording only, no test). A run that runs out of memory (a CUDA or CPU allocation error, or the system ending the process) tries again with half, and the size that worked is remembered for that model on this computer. Whether there is CUDA comes from LP (`get_accelerator`), asked once per server start in a separate process (a failed check is asked again on the next run, not on every step), and passed to each prediction, so the app never loads torch itself.
  Tests: `tests/test_predict_wrapper.py` `test_without_cuda_starts_at_8_frames_whatever_the_view_count`, `test_cpu_memory_error_retries_with_a_smaller_batch`, `test_killed_by_the_os_retries_with_a_smaller_batch`, `test_cached_size_is_per_model_and_device` (fail on the old code); `tests/routes/test_inference_frames.py` (the automatic value without CUDA, with CUDA cached or not, the smallest for several models; a run starts from the value given and passes the device on; less than 1 is refused; the device is asked once for concurrent callers and once per run; a failed check is not remembered); `run-model-inference-dialog.component.spec.ts` "prefills Frames at a time with the automatic value; left as is, each model uses its own", "runs with a changed Frames at a time", "will not run with fewer than 1 frame at a time".
* **Inference with a ViT model on the GPU starts at 32 frames at a time, not 96.** (#224, #247, Q-36, D-37) A ViT model filled a 12 GB RTX 4070 at 64 or 96 frames; under WSL2 and Windows the driver then borrows system memory instead of reporting "CUDA out of memory", so the run crawled, the app never tried a smaller size, and it remembered the slow size as one that works. Measured on 994 frames with LP 2.5.0: ViT-B DINOv3 12 min 22 s at 64 against 12 s at 32; ViT-S DINOv3 41 s at 96 and 90 s at 64 against 7 s at 32. Every ViT backbone (`vits_…`, `vitb_…`, `vitt_sam2`; LP names them all `vit…`) now starts at 32 on the GPU, and a remembered size above 32 is not used for them, including one saved by an earlier version. This also holds for a crop-and-zoom model whose detector is a ViT, since LP runs both with one batch size. A smaller size that worked is still used. A value typed in **Frames at a time** is used as typed. Convnets (ResNet, EfficientNet) and the CPU are unchanged.
  Tests: `tests/routes/test_inference_frames.py` `test_with_cuda_a_vit_model_starts_at_32` (`vitb_dinov3`, `vitb_sam2`, `vitb_imagenet`, `vits_dinov3`, `vits_dino`, `vitt_sam2`), `test_a_remembered_size_above_32_is_not_used_for_a_vit_model` (ViT-B and ViT-S), `test_a_vit_detector_in_crop_and_zoom_starts_the_run_at_32`, `test_convnets_and_cpu_are_unchanged`; `tests/test_predict_wrapper.py` `test_vit_on_gpu_starts_at_32_and_a_typed_size_is_used_as_typed` (ViT-B and ViT-S), `test_a_vit_detector_starts_a_convnet_pose_model_at_32_on_gpu` (fail on the old code except the unchanged cases).
* **Viewer: keypoints no longer trail the animal while a video plays.** (#235, #251) During playback the overlay's frame came from reading the video's `currentTime` on each animation frame. On a low-power laptop (Chrome, 48 Hz screen, the 60 fps 20 s IBL clip with 42 keypoints) that time was 1-2 frames behind the picture, and the keypoints were then drawn one screen refresh later, so in 3 measured runs they matched the picture on 0%, 75% and 0% of frames and were mostly 2-3 frames behind. Each redraw also took about 8 ms, half of it in danfo's `DataFrame.at`, which searches the index and columns on every call. The Viewer now takes the frame the browser presents from `requestVideoFrameCallback` (`currentTime` polling stays as the fallback for a browser without it) and draws it in the same refresh, and each predictions file is turned once into per-keypoint arrays indexed by frame. In 5 runs on the same laptop the keypoints matched the picture on 96-100% of frames (1-2 frames behind on the rest, mostly in the first run after loading), a redraw took about 3 ms, and Chrome dropped 0-19 video frames instead of 3-40. Pausing now stays on the frame you paused on: the videos stop on the click or key press itself (before, they played on until the pause was handled, and the counter moved 1-6 frames past it in 11 of 12 pauses), and the Viewer settles on the frame that was presented rather than on `currentTime`. In 24 mid-play pauses the counter did not move, and the counter, keypoints and picture agreed (#225). Predictions are kept as 32-bit floats, half the memory of 64-bit for long videos, and a predictions file with no rows no longer breaks the hover text.
  Tests: `video-player-state.spec.ts` "publishes the frame requestVideoFrameCallback presents, not currentTime" (fails on the old code), "stops following presented frames once paused", "pausing still settles counter, overlay and picture on one frame (#225)", "polls currentTime each animation frame when requestVideoFrameCallback is missing", "pausing stays on the presented frame when currentTime is behind it" (fails on the first version of this change), "the pause button stops the videos at once, on the frame shown", "pausing before any frame is presented settles on currentTime"; `viewer/viewer-center-panel/prediction-lookup.spec.ts` (same values as `DataFrame.at` for every frame, a missing likelihood column or keypoint, frames clamped to the file, rows placed by their frame number, a file with no rows; `keypointFrameSignals` position, visibility against the threshold and hover text follow the frame).

### [2.5.0.0] — 2026-12-04

Built for Lightning Pose 2.5.0: crop-and-zoom training needs it, and this release was checked with LP 2.5.0 installed from PyPI (training, crop and zoom, inference, recommended settings).

* **Crop and zoom (single-view projects).** (#209) Create Model has a **Crop and zoom** section: pick a **detector** (an ordinary single-view, non-context model in the project, finished or still training), and the new model trains on crops around the animal. The **box size** is a fixed size by default, filled in from the labels (99th percentile of the size each labeled frame needs, + 10%, a multiple of 32) as soon as a detector is picked on the General step (the dialog chooses the project's label file, `CollectedData.csv`, when it opens; picking another on the Data step updates it), with a warning that names any keypoint with under 95% of its labels inside the crop; a ratio of the keypoint spread is the advanced choice. Also: **anchor keypoints** (one is enough for a fixed size; a ratio box needs two, since it is sized from their spread) and the **detector confidence threshold** (0.5). Crop-and-zoom models are Supervised. A detector keeps one box setting: a second model on it gets the first one's, locked; a failed or canceled model doesn't hold the box. The setting is saved as `cropzoom.yaml` in the model folder.
  Tests: `tests/routes/test_cropzoom.py` (writes `cropzoom.yaml`, refuses bad settings, one box per detector, `test_failed_pose_model_does_not_hold_the_box`, the size suggestion and coverage); `crop-zoom-section.component.spec.ts` (detector choices, suggested size and coverage warning, typed size kept, locked box, "leaves the box free when the pose model on the detector is FAILED" / "CANCELED", "accepts one anchor keypoint for a fixed size, and needs two for a ratio"); `create-model-dialog.component.spec.ts` "a detector limits the model type to Supervised and sends the setting", "suggests the crop size from the project's label file on the General step", "multiview: no crop and zoom".
* **Training a crop-and-zoom model** needs Lightning Pose 2.5.0 or later (`litpose predict --output-dir`); with an older LP the model fails and its error says so. It waits until its detector has finished, and fails with the reason if the detector failed or is gone. Then, under the GPU lock, it copies the label file into the pose model's `detector_preds/` folder and works from that copy, so a frame labeled meanwhile can't reach the crops without a box. The detector predicts on the copy into that folder (the detector's own `image_preds/<label file>/predictions.csv`, with its train/val/test split, is left alone), LP's box stage turns those predictions into training boxes with the threshold, `litpose crop --bbox_dir` crops the frames into the detector's folder, and `litpose train --detector_model` trains. Each labeled frame gets its own box; a frame with too few confident anchors is cropped to the whole frame. The log lists the share of each keypoint's labels inside the training crops.
  Tests: `tests/test_cropzoom_train.py` (waits or fails on the detector, launches the chain, runs predict → boxes → crop → train with `--output-dir` and `--bbox_dir`, `test_frame_labeled_during_the_chain_does_not_reach_the_crops`, `test_chain_leaves_the_detectors_own_predictions_alone`, `test_predict_usage_error_says_lp_2_5_is_needed`, keeps an unlabeled first frame, gives each labeled frame its own box (real LP; skipped in CI), a failed step fails the model); `model-detail.component.spec.ts` "names the detector and shows why LPA failed the model". Also run end to end on a copy of a real project (PR #244).
* **Inference** runs a crop-and-zoom model behind its detector (`litpose predict --detector` with the box setting). A model whose detector is missing or unfinished is skipped, and the Run inference dialog says why. Every model now gets its batch size through LP's `--batch_size`.
  Tests: `test_cropzoom.py` `test_inference_runs_behind_the_detector_or_says_why_not`; `test_predict_wrapper.py` (`--batch_size`).
* **Models page:** a crop-and-zoom model and its detector can't be renamed (LP stores their paths); deleting a detector, from the Models page or the File Manager, warns and names its crop-and-zoom models. A model whose `cropzoom.yaml` can't be read is skipped with a warning in the server log (its detector can't then be protected from rename), so it doesn't break Create Model or Rename for the others; that model itself still can't be renamed. Migration 004 leaves a trained crop-and-zoom model's config alone (it points at the detector's crops).
  Tests: `test_cropzoom.py` `test_rename_refused_for_detector_and_cropzoom_model`, `test_unreadable_cropzoom_yaml_does_not_block_create`, `test_unreadable_cropzoom_yaml_does_not_block_rename`; `model-delete-dialog.component.spec.ts` "warns before deleting a detector, naming its crop-and-zoom pose models"; `test_fix_config_data_dirs_004.py` `test_trained_cropzoom_model_left_alone_untrained_fixed`.

* **Sort a label file by video and frame.** (#236) The Labeler has a sort button beside Refresh, and the File Manager has **Sort Selected** for a label file. Both rewrite the file with its rows ordered by video (session), then frame number, so `img9` comes before `img10`, and the Labeler's frame list then shows that order. Only the row order changes: header rows, columns, numbers as written and line endings are kept byte for byte, and the previous file is kept next to it as `<name>.bak`. In a multiview project every view's file gets the same order (LP pairs row *i* across views); if the view files don't hold the same frames, nothing is sorted and the message says why. An already sorted file is not rewritten. `CollectedData_new.csv` and other label files are sorted only when chosen themselves. A `bboxes…csv` paired by name with a `CollectedData…csv` blocks the sort (LP reads it in the label file's row order). Other files that list frames in the label file's order (a bbox file with another name, a camera-params CSV) are not checked or sorted; LP stops with an error if their order no longer matches. Sort refuses a CSV that isn't a label file (three header rows with x and y) and one that isn't UTF-8 text. The Labeler refuses to sort while a frame has unsaved keypoint edits.
  Tests: `tests/routes/test_sort_label_file.py` (natural order and text kept, multiview shared order, refuses mismatched views, already sorted not rewritten, `.bak` and a last row without a newline, refuses with a bboxes file, refuses a CSV that isn't a label file, refuses a non-UTF-8 file); `labeler-page.component.spec.ts` "Sort rewrites the label file by video and frame, then lists it in its new order", "refuses to sort while a frame has unsaved keypoint edits"; `label-files-panel.component.spec.ts` "sorts the selected label file on disk and says so".
* **Sort: a multiview layout the sort can't pair says what didn't match** (the frame paths, once the view is taken out of each `<session>_<view>` folder) instead of claiming the views hold different frames. The File Manager help now says which bbox file blocks the sort and that LP stops on other files whose order no longer matches (wording only, no test).
  Test: `test_sort_label_file.py` `test_multiview_refuses_when_views_hold_different_frames` (refused, nothing written).

* **Viewer: the frame counter, keypoints and picture agree for 29.97, 23.976 and 59.94 fps videos.** (#222) The app rounded a video's frame rate to a whole number, so a 30000/1001 fps video was treated as 30 fps and the Viewer showed a frame up to a few frames earlier than its counter and overlay (counter 1500 showed frame 1498, 2900 showed 2897). "Add current frame" queued the counter's frame, so it was not the frame on screen either. The frame rate is now exact (`ffprobe` returns 29.97002997…, and the video info shows "29.97 fps"), the Viewer seeks to the middle of a frame, and frame/time conversion lives in one place (`video-player/frame-time.ts`). Stored video info from older versions (`.project-cache/video-probes.json`) is read again once, so a cached rounded rate doesn't keep the problem.
  Tests: `tests/routes/test_ffprobe.py` `test_fps_keeps_ntsc_rates_exact`, `test_endpoint_returns_fractional_fps`, `test_probe_cached_before_exact_fps_is_probed_again` (all fail on the old code); `video-player-state.spec.ts` "seeks a 29.97 fps video to the middle of the requested frame", "keeps the video mid-frame after the seek is published" (fail on the old code); `frame-time.spec.ts`. Also checked in the app with all-intra videos at 30, 29.97, 23.976 and 59.94 fps that have the frame number encoded in the picture: jumps, typed times, steps, Home/End, the slider and pauses all showed the counter's frame (103 checks), and "Add current frame" at 1500 on the 29.97 fps video queued the image of frame 1500.
* **Viewer: pausing no longer leaves the counter and keypoints one frame ahead of the picture.** (#225) The frame was the playback time rounded to the nearest frame, so a pause in the second half of a frame counted the next one. The counter now names the frame on screen (frame n is on screen from n/fps until (n+1)/fps), and pausing moves every video to the middle of that frame, so the picture can't disagree with the counter. Typing a time goes to the frame that shows that time in the time field ("1.23" at 30 fps is frame 37, which starts at 1.2333 s); a time no frame shows goes to the frame on screen then (1.22 s is frame 36). Clicking into the time field and out again stays on the same frame. Pressing play starts every view from the same time, the middle of the current frame.
  Tests: `video-player-state.spec.ts` "counts the frame on screen, not the nearest frame, while playing", "pausing in the second half of a frame keeps counter and picture together" (both fail on the old code), "pausing before the first animation frame keeps the frame playback reached", "a slider move that pauses playback goes to the slider frame", "play starts every video from the same mid-frame time" (fails on the old code); `video-player-controls.component.spec.ts` "goes to the frame that shows a typed time, and clamps", "committing the shown time stays on the same frame (30, 29.97, 59.94 fps)" (600 frames at each rate).
* **Viewer: the frame-rate warning names each view's rate.** When the views of a session have different frame rates, the warning now lists them (for example "top 29.97 fps, side 30 fps"), so a 29.97 vs 30 mismatch, which the exact rates now catch, is easy to tell apart.
  Test: `frame-rate-warning.spec.ts` (names each view and its rate; no warning when the rates match or there is one view).
* **Viewer: no false "different frame rates" warning for videos with the same rate.** Rates within 0.01% of each other count as the same, so 29.97 fps files muxed with different time bases (ffprobe gives 29.97003 and 29.97016) don't warn; 29.97 against 30 still does.
  Test: `frame-rate-warning.spec.ts` "is null for the same rate muxed with a different time base".

* **Models page: log text no longer shows twice when the server is slow.** (#214) The Logs tab asked for a log again every 1.5 s even while the last request was still waiting, so a slow answer was appended twice. A log now waits for its request to finish before the next poll asks for it, and a request with no answer after 30 s is dropped and asked for again, so a hung request can't freeze that log.
  Tests: `model-detail.component.spec.ts` "shows log text once when the server answers slower than the poll" (fails on the old code), "asks for a log again after its request times out, without an error toast".
* **Models page: logs load on browsers without `AbortSignal.any` or `AbortSignal.timeout`** (Chrome before 116, Safari before 17.4). Those browsers use the page's signal alone, without the 30 s timeout.
  Test: `model-detail.component.spec.ts` "still loads the logs (Chrome < 116, Safari < 17.4)".
* **Labeler: Project keypoints to all views no longer locks the controls on a frame with no session key.** (#215) It, **Load Calibration** and **Refine calibration** are now really disabled when inactive (they only looked disabled, and could still be clicked or reached with Tab), and Project keypoints checks the session key before it locks anything.
  Test: `labeler-center-panel.component.spec.ts` "keeps the frame usable when Project keypoints to all views is pressed on a frame with no session key" (fails on the old code; it also calls the handler directly, so it fails if the session-key check moves back after the lock).
* **Create Model: a long default config path is cut short instead of making the General tab scroll sideways.** (#230) Layout only; checked in the app at 1280 px with a long project path and with the GitHub link (no project default config). No unit test.
* **README and PyPI page: the address after `litpose run_app`.** They said to open `http://localhost:4200` (the development server); `litpose run_app` serves on `http://127.0.0.1:8080` by default and prints its address. Wording only, no test.

* **Developers: the inference-wrapper tests run anywhere and in CI.** (#208, #229) `tests/test_predict_wrapper.py` no longer needs a conda env named `lp`, runs from any directory, and keeps its batch-size cache in its own temp folder (`LITPOSE_PREDICT_BATCH_SIZE_CACHE`), so a real inference run no longer changes its results. Users' cache stays at `/tmp/litpose_predict_batch_size_cache.json`.
  Test: `test_predict_wrapper.py` `test_caching_logic` (writes and reads the cache at the configured path; failed before the change).
* **Developers: release descriptions are summaries for users.** `scripts/publish_github_release.sh` now uses `docs/releases/<version>.md` as the GitHub release description instead of copying the CHANGELOG section, and stops if that file is missing. The file is a short, organized summary written in the release PR (see `docs/releases/README.md`; `2.4.4.0.md` holds the summary now on the v2.4.4.0 release). The CHANGELOG stays the full record. `--dry-run` runs the checks and prints the notes without tagging or publishing; on a branch, the branch and clean-tree checks are warnings. The script runs `python3` (or `$PYTHON`), so it no longer stops where only `python3` is on PATH. DEV.md's release steps describe this.
  Tests: none automated (shell script). Checked by hand: `--dry-run` on a release branch prints the notes and warns about the branch and uncommitted files, creating no tag or release; with the notes file missing it stops with an error; an unknown option prints the usage.

### [2.4.4.0] — 2026-11-03

Built for Lightning Pose 2.4.4.

* **Create Model: more training options, recommended settings, and a project default config.** (#190)
  * **Training tab:** **Image size** (height and width, multiples of 128), **Learning rate** (still 5e-5 for ViT backbones on single-view projects until you change it; before, that was set without showing it), and **DLC-LR** augmentation (adds 180° rotations). A collapsed **Advanced** section has **Optimizer** (Adam / AdamW), **Heatmap loss** (MSE, KL, JS), **Early stopping** with its patience, and **Horizontal flip** for single-view projects, which is off with the reason when a `_left` keypoint has no `_right` partner (LP's rule). **Data tab:** a **Model** seed beside the data split seed. Every new field starts from the base config.
  * **Use recommended settings** (Training tab, once a label file is chosen) runs Lightning Pose's recommender (`litpose recommend`, LP 2.4.1 or newer) on the chosen label file and this machine's GPU, fills the model, backbone, image size, batch sizes, epochs, optimizer, learning rate, augmentation and unsupervised losses, and lists LP's reason for each. Single-view projects can tick **Top-down view of a freely moving animal**. It runs in a separate process, so the app server never holds GPU memory.
  * **Project default config:** the General tab says whether the form builds on the project's `configs/default.yaml` or on LPA's built-in default, and offers **Create project default config**, which writes LPA's default there (never overwriting). New projects get `configs/default.yaml` instead of the two `configs/config_default*.yaml` copies, which nothing read. An existing `configs/default.yaml` is kept. Existing `config_default*.yaml` files are left alone.
  * **Built-in defaults now match LP 2.4.4:** unsupervised loss `log_weight` 11.0 (was 10.7), `imgaug_hflip: false`, early stopping keys in the multiview default, and `test_videos_directory: ${data.video_dir}`. Kept on purpose: 256×256 images (LP leaves them unset), the multiview unlabeled batch sizes (#44), the multiview reprojection weight `null` (#102), and no Hydra `hydra:` block (LPA reads configs with OmegaConf, which can't resolve `${now:...}`).

Tests: `create-model-dialog.component.spec.ts` ("learning rate": ViT starts at 5e-5 on single-view, a typed rate survives a backbone change, multiview uses the base rate; "training options": fields start from the base config, image size, optimizer, heatmap loss, early stopping and model seed reach the config, a size that isn't a multiple of 128 is refused, DLC-LR is offered, horizontal flip writes `imgaug_hflip`, is off with the unpaired keypoint named, and is absent for multiview; "project default config": the line says which config is used and Create writes it; "recommended settings": needs a label file, fills the form and lists LP's reasons); `tests/routes/test_model_configs.py` (bundled defaults load and carry LP's values; `writeDefaultModelConfig` writes the single-view or multiview default and never overwrites; CreateNewProject keeps an existing `configs/default.yaml`; `recommendModelConfig` runs the script with the label file's CSVs, views, videos folder and top-down flag, refuses paths outside the project, and reports the script's error; the script passes the label file's views and videos folder to LP's recommender); `tests/routes/test_project.py` (a new two-view project gets the multiview default as `configs/default.yaml`). Also run through the app on mirror-mouse-separate: `recommendModelConfig` returned LP's recommendation in about 2 s. The dialog itself was not tried in the browser.

* **Labeler: Refresh waits for a save.** The Refresh button is off while a save is being written, so it can't reload the label file before the save lands. A save that finishes after a Refresh is now applied: before, it was ignored, the frame kept its old labels on screen, and **Save and next** didn't move on.

Tests: `labeler-page.component.spec.ts` "keeps Refresh off while a save is being written" and "applies a save that finishes after a Refresh (Save and next still moves on)" (both fail on the old code); `labeler-center-panel.component.spec.ts` "reports saving while a save is written, and done when it finishes".

* **Development:** `ProjectInfoService.allViews` is now only the project's views. The `"unknown"` placeholder for files with no project view is `UNKNOWN_VIEW` (`utils/session-view.ts`), added only where files are grouped and in the Viewer's own view selection. The Viewer's `listed-views.ts` filter is gone, and the Extract Frames name check treats any named view as multiview (`allViews().length > 0`, same behavior as before). The web UI's list of formats only LP can read (`image-formats.ts`) is checked against `image_formats.py` by a backend test.

Tests: `project-info.service.spec.ts` (allViews has no placeholder); `label-file-template-validator.spec.ts` (a one-view project still needs a `*`, a single-view project doesn't); `tests/test_image_formats.py` `test_web_ui_lp_only_formats_match`, `test_web_ui_lp_only_message_matches` (each fails when the TypeScript copy differs).

* **File Manager: renaming a labeled-data folder updates every file that points at it.** The rename now rewrites the image paths in every label CSV under the data directory (as before this version, not only CSVs at the top level), so a label file inside a session folder or in a subfolder keeps working. It also updates the remaining frames in each `*.unlabeled.jsonl` queue, which used to keep the old folder name and show "image could not be loaded". All the rewritten files are committed together: if one can't be written, every file keeps its old content and the folder is moved back. Line endings (CRLF) are kept. Model folders are not touched.

Tests: `tests/routes/test_rename_project_files.py` (a CSV inside the renamed folder and one in a subfolder are rewritten; queue paths are rewritten, including a `\` path, while other entries and an unreadable line stay as stored and a queue under `models/` is untouched; CRLF line endings are kept; a failed commit moves the folder back and leaves every file unchanged). The first three fail on the old code.

* **Create Model: a negative Train prob no longer freezes the dialog.** Typing a negative value into **Train prob** with a label file chosen made the Pose PCA frame check loop forever and hang the browser tab. The check now runs only for a positive train and val fraction.

Tests: `create-model-dialog.component.spec.ts` "does not hang or block Pose PCA while a negative Train prob is typed"; `pose-pca.spec.ts` "is Infinity, without searching, when the train fraction is not positive".

* **Viewer: no "unknown" view in the Views panel.** In a multiview project, the **Views** panel listed the project's views plus one called "unknown". It now lists only the project's views. "unknown" is a placeholder for video files whose name doesn't end in a project view; those videos are not part of any session, so the row never controlled anything. Single-view projects still don't show the panel.

Test: `listed-views.spec.ts` (the Views panel list is the project views without "unknown", in order). The Viewer page itself has no spec.

* **Labeler: Refresh button.** A refresh button next to the label file picker reloads the label file list, the open label file's labels and remaining frames, and the images, without reloading the browser tab. Use it after frames or labels change on disk (another tool, a script, a second tab) or after images failed to load. The open label file and frame stay open; a labeled frame keeps its view. If any frame has unsaved keypoint changes, Refresh asks first, and **Cancel** keeps them. If the open frame or label file is gone after the reload, it is closed with a warning. If the reload fails (for example a network drop), what was shown stays and an error toast says why. Refresh writes nothing to disk. Closes #165.

Tests: `labeler-page.component.spec.ts` "Refresh" (reloads label files and labels, a new frame appears, the open frame stays and images get a new reload number; with unsaved edits it asks first and Cancel keeps them; a removed frame or label file is closed with a warning instead of an error; a failed reload keeps what was shown and shows an error toast); `image-label-widget.component.spec.ts` "loads the images again, and retries failed ones, after the Labeler is refreshed"; `labeler-center-panel.component.spec.ts` "keeps the open view when the frame is replaced by a reloaded copy (Refresh)".

* **Video upload:** Picking a video that is already in the upload list no longer adds it a second time. Before, picking the same videos again (for example to add a missing camera view) listed them twice, and both copies were transcoded at once, which could show an ffmpeg error. Applies to **Upload a new session** (Extract Frames, Viewer, Run inference). Closes #87.

Tests: `video-import.store.spec.ts` (picking `s1_top.mp4` again leaves one row; after picking two videos twice, starting the import transcodes each once; both fail on the old code).

* **Labeler: Keep selected also stops the jump to the next keypoint.** With **Keep selected** on, placing a keypoint that had no label keeps it selected, so you can place the same body part in every view and frame without reselecting it. With the switch off, placing a keypoint still selects the next unlabeled keypoint, as before. The switch's tip now says it keeps the keypoint after placing it too.

Tests: `labeler-center-panel.component.spec.ts` "placing a keypoint selects the next unlabeled one unless Keep selected keypoint is on" (off: placing `nose` selects `ear`; on: placing `ear` keeps `ear`; fails on the old code). The tip change is wording only, no test.

* **File Manager:** The model check no longer flags files LP writes into `video_preds/` beside each prediction CSV: `<video>_temporal_norm.csv`, `<video>_pca_singleview_error.csv`, `<video>_pca_multiview_error.csv` and `<video>_pixel_error.csv` (metrics), `<video>_bbox.csv` (`litpose create_bbox`), and the `labeled_videos/` folder. Before, a metric file was reported as "Unknown view: norm" (or `error`, `bbox`). The prediction name in front of the suffix is still checked, so a metric file for a view the project doesn't have is still reported. A view that is itself named like a suffix (for example `bbox`) keeps its own prediction files valid.

Tests: `tests/routes/test_validate_project_files.py` (`test_validate_models_accepts_lp_metric_bbox_and_labeled_video_files`: LP metric, bbox and labeled-video files pass, an unknown view in a metric file and an unknown subdirectory are still reported; fails on the old code. `test_validate_models_view_named_like_an_lp_suffix`: a project view named `bbox` keeps `sess_bbox.csv` valid).

* **EKS models:** Every project can create an EKS model again; single-view projects had no **EKS ensemble model** entry. The **Create EKS Model** dialog has a **Smoother** choice: **Linear** or **Nonlinear**. Nonlinear uses the camera calibration and needs a multiview project with `calibration.toml` or at least one `calibrations/<session>.toml`. When it can't be chosen, a tag beside it says why (needs a multiview project, or needs camera calibration). The choice is saved as `smoother` in `ensemble.yaml`; models created earlier have no `smoother` and stay linear. Single-view EKS runs the single-camera smoother and writes `video_preds/<session>.csv`. During inference, nonlinear EKS uses `calibrations/<session>.toml` for a session, else `calibration.toml`. A session with neither is skipped, not smoothed linearly; the end of the inference log lists each skipped session under its EKS model, and the finished task says how many were skipped. As in LP, the calibration's camera names must match the project views in the same order; a session whose calibration doesn't match is not smoothed and is reported as an error in the task. Nonlinear EKS also saves its 3D estimates to `video_preds_3d/<session>.csv` in the EKS model folder. EKS now runs in 64-bit floats. In 32-bit, EKS 4.6.0 returned NaN for whole keypoints when the smoothing parameter was large (the default 1000) and the members agreed closely; with two members on mirror-mouse-separate that was 5 of 7 keypoints (nonlinear) and 1 (linear). 64-bit gave no NaNs at about the same run time. The **Create EKS Model** dialog says "EKS works best with an *odd* number of ensemble members" when an even number is selected; Create is still allowed. (#150)

Tests: `tests/routes/test_eks.py` (a single-view project creates a linear EKS model; nonlinear is refused for a single-view project and for a multiview project with no calibration, and allowed with only a session calibration; the EKS command uses the session calibration, else the project one; linear and older `ensemble.yaml` files pass no calibration; single-view EKS reads `<session>.csv` from each member; sessions with no calibration are skipped and listed at the end of the log; a session calibration with the cameras in another order fails that session and the others still run); `tests/test_run_eks.py` (multiview and single-view EKS are called with JAX 64-bit on; fails on the old code); `create-eks-model-dialog.component.spec.ts` (Nonlinear is disabled with a "multiview" reason in a single-view project and a "calibration" reason without calibration files; a single-view project creates a linear model; a multiview project with calibration creates a nonlinear model; selecting 2 members shows the odd-number warning and Create stays enabled, 1 or 3 shows none). With two members on mirror-mouse-separate, nonlinear EKS through the app now writes no NaNs (it wrote NaN for 5 of 7 keypoints in 32-bit); that run is not in the test suite. `run_eks.py` was also run by hand with eks 4.6.0 on made-up predictions for the single-view, one-view, linear and nonlinear cases; that run is not in the test suite.

* **Projects page:** A **Show details** toggle next to **New Project**. Turned off, each project card shows only its name and the Sessions / Labels / Models row; data and model directories, views, keypoints and labeling progress are hidden. A stats error and the card's options menu still show. The page keeps its width, and wide windows fit three cards per row instead of two. The setting is on by default and is remembered in the browser.

Tests: `home-page.component.spec.ts` (details shown by default; turning the toggle off hides paths, views, keypoints and labeling progress, keeps the name and stats row, and is remembered; a page opened after turning it off starts with details off; the stats error and options menu stay with details off; the page stays full width and the card grid uses three columns on wide screens only with details off).

* **Label files:** Any `.csv` directly in the data directory can be a label file. It is hidden from the Labeler and Viewer only when it cannot be read as a label table. A missing frame, an unusual index path, or a keypoint mismatch is a warning in File Manager, and the file stays usable.

Tests: `test_validate_label_csv_hides_only_unusable_files` (a readable root CSV with a missing image stays in the label picker; a file that is not a label table does not; a CSV in a subdirectory is not listed).

* **Labeler:** A frame at the start of a video (frame 0 or 1) shows its own image under its keypoints. It used to show frame 2, so labels could be placed on the wrong picture. Temporal context uses the same five frames as Lightning Pose training: frames before the start repeat frame 0, a frame that does not exist shows the current frame, and the frame number is the first number in the file name. An image whose file name has no number is shown, and temporal context is disabled for it.

Tests: `temporal-context.spec.ts` (frame 0 gives `[0, 0, 0, 1, 2]`, frame 1 gives `[0, 0, 1, 2, 3]`, no digits gives no context, the first number in the name is used and every copy of it is replaced, padding grows past its width); `image-label-widget.component.spec.ts` (frames 0 and 1 show their own image, a name with no number shows the image, the chosen slot is shown, a slot that fails to load shows the current frame, and on the last frame of a video slots +1 and +2 show the current frame).

* **Labeler:** **Temporal context** has **Play** / **Pause**, **Previous** / **Next context frame**, and five dots you can click to jump to a frame. A label says which frame is shown (−2, −1, current, +1, +2), and when a slot shows a different frame it names that frame and why, for example “Showing: current in place of +2 (not found)” or “Showing: −1 in place of −2 (before the video starts)”. Keypoints show again when paused on the current frame. Opening another frame returns to the current frame. The controls are disabled, with a tip that says why, when the image file name has no frame number, when the frame's own image cannot be loaded, or when none of the frames around it were found (for example frames imported without their neighbors). Opening a frame again tries its images again. Playback stops and the current frame is shown.

Tests: `temporal-context.spec.ts` (stepping stops at −2 and +2; playback runs −2 … +2 and back and continues from where it was paused); `labeler-center-panel.component.spec.ts` (step buttons, dot clicks, Play then Pause holds the frame, a new frame returns to current, controls disabled with a tip when the file name has no frame number, the frame's own image fails (that tip wins over context frames not found), or the context frames are not found, and playback stops then; the label names the substitute frame); `image-label-widget.component.spec.ts` (keypoints shown only when paused on the current frame; `contextFramesMissing` is true only when every frame but the current one fails to load, not at the end of a video; `contextSlotViews` marks before-start and not-found slots; `currentFrameMissing`; failed images are tried again when the frame is opened again). `temporal-context.spec.ts` also covers `contextFrameOffsets` and `contextShowingText`.

* **Labeler saves:** A save writes every view's label file and labeling queue together. If any file fails to write, all of them are put back as they were, so one view can no longer end up with new labels while another keeps the old ones. If putting a file back also fails, the error names each affected file and the backup that holds its previous labels. A Labeler save and Extract Frames no longer overwrite each other's changes to the labeling queue.

Tests: `test_file_transaction.py` (a failure replacing the first, a later, or a new file restores every file and leaves no temp or backup files; a restore that fails names the file and keeps its backup; a failed backup changes nothing); `test_save_mvframe.py` (multiview save succeeds and cleans up; a failure replacing either view's CSV or either sidecar leaves all four files byte-for-byte unchanged; an unrestorable failure keeps the backup; a rejected view leaves no temp files; deleting the last frame works; adding to the queue waits for a save).

* **Project list:** `projects.toml` is written through a temp file, so a crash while saving it no longer empties the project list. A symlinked `projects.toml` stays a link.

Tests: `test_write_projects_toml_failure_keeps_old_registry` (a TOML write that fails partway leaves the old file and no temp file), `test_write_projects_toml_keeps_symlink`.

* **Keypoint markers:** In the Labeler and the Viewer, markers are drawn at the exact keypoint position at every marker size and zoom. They no longer shift when the size changes, turn capsule-shaped, or have their cross off center. Dragging a keypoint moves it by exactly the pointer's movement.

Tests: `keypoint-container.component.spec.ts` "markers" (circle centered on a fractional position with radius half the size, at sizes 5 and 10; the cross meets at the position; the selected ring; clicking a marker selects it; a drag moves the keypoint by exactly the pointer movement; Viewer markers keep their shadow).

* **Keypoint labels:** In the Labeler and the Viewer, a keypoint's name avoids corners that sit nearer another keypoint's marker than its own, so close keypoints are less likely to be mixed up. Such a corner is used only when every corner is worse. On the fly-anipose-tiny labels (8,820 names, default sizes), names nearer another marker dropped from 17.4% to 8.6%.

Tests: `keypoint-label-placement.spec.ts` "nearer another marker" (a corner 4px from another marker is skipped and the chosen corner is nearer its own marker; a farther marker keeps the lower-right; two markers a few pixels apart each get a name nearer their own marker); the existing corner-stickiness case now uses labels that overlap without a marker nearby.

* **Keypoint labels:** The black outline around a keypoint name scales with the label size. Small labels (1–4px) no longer show large black spiky shapes when zoomed in; every size has the outline the default 8px label has.

Tests: `keypoint-container.component.spec.ts` "label outline" (outline width is a quarter of the font size at 2px and 8px); `keypoint-label-placement.spec.ts` `labelStrokePad` (placement pads by half the outline at each size).

* **Image formats:** Labeled frames in any format that both Lightning Pose and the browser can read now show in the app, in any letter case: `.jpg`, `.jpeg`, `.jfif`, `.png`, `.apng`, `.bmp`, `.gif`, `.webp`, `.avif`. Before, only lowercase `.png` and `.jpg` showed, so frames like `img0001.JPG` were broken images. File Manager no longer flags these frames. Frames LP trains on but the browser cannot show (TIFF, PPM/PGM/PBM/PNM, TGA, JPEG 2000) get a File Manager warning, and the Labeler says so in place of the image. Validation results saved before this change are checked again.

Tests: `test_read_file.py` (each browser format served in upper and lower case with its content type; TIFF and JPEG 2000 refused with the can't-show message; other files still refused; CSVs keep `no-cache`); `test_image_formats.py` (Pillow reads every listed format; lookups ignore case); `test_validate_project_files.py` (`.JPG`, `.jpeg`, `.webp` and `.tif` frames are accepted in a label CSV and in `labeled-data/`, TIFF gets one warning, other files are still unexpected; a result saved under older rules is dropped); `image-formats.spec.ts`; `image-label-widget.component.spec.ts` "frame image message" (a TIFF frame shows the message right away; a failed frame says it could not be loaded); `labeler-center-panel.component.spec.ts` (temporal context tip for a TIFF frame).

* **Create model:** Changing **Epochs** also scales the epochs when the backbone unfreezes, when the learning rate drops, and (where the base config sets them) when patch masking ramps and the unsupervised losses start, by epochs ÷ the base config's `max_epochs`. A model with fewer than 250 epochs no longer fails at the start of training with `milestones must be <= training.max_epochs`; 100 epochs gives unfreezing epoch 7 and drops at 50, 67 and 83. 300 epochs writes the same config as before. The resulting schedule is shown under Epochs. A project `configs/default.yaml` that counts in steps (`max_steps`) is left as it is, and Epochs is disabled with a note.

Tests: `epoch-schedule.spec.ts` (unchanged at 300; 150, 600, 50 and 100 scale as in #172; 5 epochs gives unfreezing 1 and milestones 3, 4, 5; every count from 5 to 400 stays increasing and `<= max_epochs`; a project config with `max_epochs: 1000` scales relative to it; step-based and non-`multisteplr` configs); `create-model-dialog.component.spec.ts` "epochs scale the schedule" (the previewed config for 100 and 300 epochs, the hint under Epochs updates when Epochs is typed, a step-based base config gets no `max_epochs` and Epochs is disabled).

* **Create model:** **Pose PCA** is unchecked and disabled when the chosen label file has too few labeled frames for it. LP needs two training frames per keypoint, and the dialog counts training frames the way LP splits train and validation. The tip says how many frames are needed and how many there are, for example "Pose PCA needs at least 35 labeled frames for 17 keypoints (you have 34)." It is checked again when the label file or the train/validation split changes. A new `countLabeledFrames` call counts the frames in a label CSV as LP reads it.

Tests: `pose-pca.spec.ts` (train counts match LP's `split_sizes_from_probabilities`; 17 keypoints at 95/5 needs 35 frames; 10 keypoints at 80/20 needs 24); `create-model-dialog.component.spec.ts` "Pose PCA needs enough frames" (34 frames: disabled, unchecked, tip text, `pca_singleview` left out of the config; 35 frames: available; changing the split disables it and changing back restores the check); `test_count_labeled_frames.py` (an all-empty first row is counted, as LP does; absolute and data-dir-relative paths; a path outside the data directory is refused).

* **Extract frames on Windows:** Extracted frames are added to the labeling queue as `labeled-data/<session>_<view>/<name>.png`, with `/`. They used to be written with `\` on Windows, while other project files use `/` so a project can be copied to another OS. A queue that already holds `\` paths is read with `/`: the Labeler shows those frames at their `/` path, a frame already queued with `\` is not queued again, and saving the frame removes it from the queue.

Tests: `test_extracted_frame_is_queued_with_forward_slashes` (a Windows-style path is queued with `/`); `test_queue_with_backslash_and_slash_entries_counts_the_frame_once` (adding the `/` spelling of a `\` entry leaves the queue unchanged, and saving the frame removes it); `test_queue_entry_reads_backslashes_as_slashes`; `label-file-fetcher.service.spec.ts` (a `\` queue entry opens at its `/` path).

* **Sessions and views:** A multiview video, label CSV, prediction or labeled-data folder name is split into session and view at the last `_` everywhere in the app: the Viewer and Labeler session lists, the Viewer's prediction list, the Labeler's matching of a frame across views, the File Manager, the project list card counts, inference and EKS. The Viewer and Labeler used to take the first project view found anywhere in the name, so with views `cam1` and `cam10` the file `trial_cam10.mp4` was read as session `trial_*0`, and with views `top` and `side` the file `stop_top.mp4` was not grouped with `stop_side.mp4`. A name whose part after the last `_` is not a project view is listed on its own as an unknown view, as before. The project settings help now describes this rule.

Tests: `session-view.spec.ts` (last `_`; `cam1`/`cam10`; `stop_top`; unknown view, single-view and a view with `_` give no key; labeled-frame folders pair by `<session>_*`); `session.service.spec.ts` (sessions `trial_*` with views `cam1` and `cam10`; `stop_*` with `top` and `side`; `mouse1_back` on its own as unknown; prediction CSVs under the same keys); `test_session_view.py`; `test_inference.py` (the same names give sessions `trial` and `stop`; an unknown view is its own session).

* **Camera view names:** A new project can't be created with `_` in a view name. The form says why: "View names can't contain _ (cam_top), because video and folder names are split at the last _. Use - instead (for example cam-top)." An existing project with such a view shows the same text as a warning and can still be saved, and the File Manager Videos and Labeled Image Folders panels show it at the top, adding that those files show as Unknown view. View names, and keypoint names, that differ only in letter case (`Top`, `top`) get a warning.

Tests: `project-settings.component.spec.ts` "view and keypoint name checks" (new project with `cam_top`: error text and Save disabled, enabled after `cam-top`; existing project: warning and Save enabled; `Top`/`top` views; `Nose`/`nose` keypoints); `name-checks.spec.ts`; `view-underscore-notice.spec.ts` (both panels show the notice for `cam_top` and nothing without); `test_create_rejects_underscore_view_and_update_allows_it`.

* **Calibration files:** A session calibration renamed or imported with an upper-case extension (`mouse1.TOML`) is saved as `calibrations/mouse1.toml`, the name Lightning Pose looks for. Calibration paths (`calibrations/<session>.toml`, `calibration.toml`, and the backups in `calibrations/backups/`) are now defined in one place in the app. No files move.

* **Bundle adjustment:** The backup of a replaced session calibration is named `calibrations/backups/<session>.<date>-<time>.toml` (for example `mouse1.20261028-101500.toml`). It used to be `<session>_og-<date>-<time>.toml`; existing backups keep their names. The dialog shows the new name.

Tests: `test_calibration_routes.py` (the session calibration is found before `calibration.toml`; saving a session calibration backs up into `calibrations/backups/` and not `calibration_backups/`; import writes `calibrations/sess.toml` and `calibration.toml`; rename writes `calibrations/mouse1.toml`, and `mouse2.TOML` becomes `mouse2.toml`; renaming `calibration.toml` is refused); `test_calibration_paths.py` (the three paths, including the backup name bundle adjustment writes; the session listing skips `backups/` and non-`.toml` files; the session id rule).

* **Labeler:** While the image shows a context frame instead of the current frame (another dot, or playing), a bright, warning-colored **Back to the current frame** button appears to the right of the temporal context dots. One click stops playback and shows the current frame and its keypoints again. It also reminds you that you're not looking at the current frame.

Tests: `labeler-center-panel.component.spec.ts` (the button is hidden on the current frame, appears with the warning color and its tip after picking +2, and returns to current; while playing, one click stops playback and returns to current).

* **Keypoint labels:** In the Labeler and the Viewer, keypoint names are drawn as SVG text with a round-cornered black outline. The outline no longer has pointed spikes at sharp letter corners (the tips of "1", "2", "A"), at any zoom. Label size, opacity and placement are unchanged.

Tests: `keypoint-container.component.spec.ts` "labels" (names are SVG text with a round-joined black outline drawn under the letters; the outline is a quarter of the font size, 0.5px at 2px and 2px at 8px; a name is placed at the lower-right of its marker in image coordinates); `keypoint-label-placement.spec.ts` "label outline" (placement padding).

* **Labeler side panel:** Save, Save and next, Next and Revert now sit right under the keypoint list, above Multiview tools and View options. In View options, image size goes up to 1600px (was 1200px), image brightness and contrast both run 0–2 (were 0.3–1.7 and 0.5–1.5; 1 is still unchanged), and keypoint opacity goes up to 1 (was 0.6).

Tests: `labeler-center-panel.component.spec.ts` "side panel" (the buttons come after Keypoints and before View options; the Image size, Image brightness, Image contrast and Keypoint opacity sliders have the new limits).

* **Skeleton wording:** The skeleton sliders in the Labeler and the Viewer are named **Skeleton thickness** and **Skeleton opacity** (were "Bone …"). The skeleton settings page says "Each pair will be connected with a line in the Labeler and the Viewer."

Tests: `skeleton-view-options.component.spec.ts` (the slider names and labels, no "Bone"). The settings-page sentence is wording only and has no test.

* **Labeler:** Keypoints start at opacity 0.5 (was 0.15), and the opacity Reset button goes back to 0.5. An opacity you already set in this browser is kept. The Viewer's default (1) is unchanged.

Tests: `labeler-view-options.service.spec.ts` (with nothing saved, opacity starts at 0.5 and Reset returns to 0.5; a saved opacity is kept).

* **Labeler Next:** In a multiview project, **Next →** shows the next view of the same frame, and moves to the next frame only from the last view, like **Save and next**. It still does not save. When Next or Save and next moves on from the last view, the next frame opens on its first view (a labeled frame used to open on the view you were on). Single-view projects work as before. Closes #152.

Tests: `labeler-center-panel.component.spec.ts` "Next and keypoint selection" (Next walks top → side → front, then asks for the next frame, which opens on its first view, with no save; from a single view it asks for the next frame; it is inactive on the last view of the last frame; Save and next from the last view opens the next frame on its first view).

* **Labeler Back:** A new **← Back** button beside **Next →** mirrors it: it shows the previous view of the same frame, and from the first view opens the previous frame on its last view. It does not save; edits stay on the frame you leave. It is inactive on the first view of the first frame. Closes #147.

Tests: `labeler-center-panel.component.spec.ts` "Back walks the views back, then opens the previous frame on its last view, without saving" (front → side → top, then asks for the previous frame, which opens on front; no save; inactive on the first frame); `labeler-page.component.spec.ts` "Back from the first remaining frame opens the last labeled frame without saving, and is unavailable on the first frame".

* **Labeler: Clear values.** A red **Clear values** button (✕) at the top of the open Keypoints panel unplaces every keypoint in the selected view, leaving the other views alone. Nothing is saved until **Save**, and **Revert changes** brings the points back. It is inactive when the view has no placed keypoints. Closes #151.

Tests: `frame.model.spec.ts` "FVUtils.clearKeypoints" (empties one view, marks the frame edited, leaves the other view unchanged, Revert restores it); `labeler-center-panel.component.spec.ts` "Clear values empties the selected view only, without saving".

* **Labeler: Keep selected keypoint.** A new **Keep selected** switch at the top of the open Keypoints panel, beside **Clear values** and above the keypoint list. When on, the selected keypoint stays selected when you change view (filmstrip, Next, Save and next) and when the next frame opens, including a frame from the remaining list, so you can label one body part through every view. Off by default (the first keypoint is selected, as before). The setting is remembered in the browser. Closes #153.

Tests: `labeler-center-panel.component.spec.ts` "selects the first keypoint on a new view unless Keep selected keypoint is on" (off: the first keypoint after Next; on: the same keypoint on the next view and on a remaining frame); `labeler-view-options.service.spec.ts` "keep selected keypoint" (off by default, saved when turned on, on again after a reload).

* **Show skeleton (Labeler and Viewer):** when the project defines no skeleton pairs (no `skeleton` key, or an empty list), the switch shows off and is inactive, with a note to add pairs in project settings. It used to show on with nothing to draw. The saved setting is not changed, so a project with pairs still opens with the switch the way you left it (on by default).

Tests: `skeleton-view-options.component.spec.ts` "shows the switch off and disabled when there are no skeleton pairs, without changing the saved setting" (off and inactive with no pairs, no sliders, back on once pairs exist, no change emitted); `labeler-center-panel.component.spec.ts` "shows Show skeleton off when the project defines no skeleton pairs".

* **View options, Labeler and Viewer: Show slider numbers.** A new **Show slider numbers** switch at the bottom of View options, off by default and remembered in the browser per page. When on, every View options slider shows its value under it (image or video tile size, brightness, contrast, keypoint opacity and size, label size, skeleton thickness and opacity). When off, none do; the image size, video tile size, keypoint and skeleton numbers that used to show all the time are hidden until you turn it on.

Tests: `labeler-view-options.service.spec.ts` "show slider numbers" (off by default, saved when turned on, on again after a reload); `labeler-center-panel.component.spec.ts` "Show slider numbers shows the View options values only while on"; `skeleton-view-options.component.spec.ts` "shows the thickness and opacity values unless showValues is off". The Viewer has no page spec; it uses the same switch and the same skeleton input.

* **View options switches are green.** Keep selected, Keypoint labels and Show skeleton now use the same green (primary) style as Pixel grid overlay. Test: `labeler-center-panel.component.spec.ts` "shows every switch in the side panel in the primary (green) style".

* **Viewer View options** now match the Labeler's layout: video tile size, then keypoint settings, then skeleton settings, with a divider between groups and **Show slider numbers** last after its own divider. The Viewer sliders and the Keypoint labels switch got `aria-label`s. No test (the Viewer page has no spec).

* **Labeler frame buttons:** **Save**, **Save and next**, **← Back**, **Next →** and **Revert changes** show a tooltip only while inactive, saying why (for example "No changes to save." or "Already on the last view of the last frame."). The always-on tips on Save and next, Back and Next are gone. The delete button keeps its tooltip.

Tests: `labeler-center-panel.component.spec.ts` "frame buttons have a tooltip only while inactive, saying why; Delete always has one" (no tip on any active button; each inactive button has a reason; Delete has a tip in both states).

* **Labeler View options** are grouped into context, image, keypoint and skeleton settings, with a divider between groups. **Pixel grid overlay** stays last, after its own divider. The settings and their saved values are unchanged.

Tests: `labeler-center-panel.component.spec.ts` "puts Keep selected and Clear values above the keypoint list, outside the header" (both controls are in the bar above the list, the panel header has no button, the switch appears once); "groups View options into Context, Image, Keypoints and Skeleton, with the pixel grid on its own" (each control is in its group, the pixel grid is in none and comes after Skeleton).

### [2.4.2.3] — 2026-10-15

* **File manager:** Validation results and video probe results are kept in `.project-cache` in the project data directory. Opening a file panel shows the last check when the file is unchanged. A changed file, a deleted frame, or a keypoint change is not shown as OK until Validate runs again. Checking a video skips ffprobe when the file is unchanged, and a replaced video is not treated as all-intra from the old result.
* **Extract frames:** A session missing a camera view cannot be extracted. A frame that is already labeled or already in the labeling queue is not added again. In the Viewer, adding a frame shows a toast that names that frame and then goes away. Toasts share one duration, `ToastService.durationMs`.
* **Folder picker:** The path dropdown scrolls when a directory has more subfolders than fit on screen.
* **Multiview:** A project with exactly one camera view cannot be created or saved. Leave camera views blank for a single-view project. Projects that already have one view still open.
* **ffmpeg:** If ffmpeg or ffprobe is missing from PATH, a warning stays in the top bar. Videos will not open until both are installed.
* **Windows:** On native Windows, the top bar says labeling works here and training, inference, and video processing should run in WSL.
* **Keypoints:** Changing keypoint names warns that existing label files keep the old columns. Saving a label whose keypoint is not a column in that CSV shows an error and does not write the file.
* **Buttons:** Text buttons that were blue are green, including Cancel, Back, Close, and OK. Red buttons are unchanged.
* **Labeler:** The right-hand controls sit in a panel you can drag wider or narrower. The frame stays in the center. A large frame or a long side panel scrolls in place. The frame list stops when it meets the right-hand panel.
* **Viewer:** Views, models, and the other controls sit in a panel you can drag wider or narrower. Videos stay in the center, with the playback bar along the bottom of that center region. Either side panel can cover a video tile, and both stop at the playback bar instead of running off the screen.
* **View options:** In the Labeler, **Pixel grid overlay** is last in the list. **Show skeleton** uses the same label-then-toggle layout as the other switches in the Labeler and Viewer. All View Options toggles use the same size. **Image size** sets how large the frame is shown, the same way **Video tile size** works in the Viewer. **Keypoint label size** sits under **Keypoint labels** and is hidden while labels are off.
* **Labeler:** Keypoint markers and labels are sharp as soon as a labeled frame opens. They no longer stay blurry until you move a point or change marker or label size.
* **Keypoint labels:** In the Labeler and the Viewer, a name sits in the lower-right when that corner stays inside the frame and does not cover another name or marker. Otherwise it uses another corner until the lower-right is free again. The gap between the name and its marker stays the same when the label size changes. Names stay hidden until they can be placed, and the gap follows the letters rather than the em box.
* **Labeler:** Saving a labeled frame succeeds when the unlabeled-frame list is empty or has a blank line. A failed save shows the server error instead of `[object Object]`.
* **Viewer:** On a single-view project, the **Views** list is hidden. A video tile shows the info icon, then the view name only when the project has more than one camera, then the video file name.
* **Viewer:** A message sits just above the playback bar instead of covering it.
* **Labeler:** The frame sits in a tile with a header: an info icon for the image path, the view name when the project has camera views, the image file name, and a close button that returns to the frame list.
* **Labeler and Viewer:** The frame is as tall as the picture. A wide image or video no longer sits in a square with empty space underneath. The top corners of the tile stay rounded; the bottom corners are square.
* **View options:** **Image size** and **Video tile size** go up to 1200px.
* **Labeler and Viewer:** The left and right panels scroll up and down only. A long name no longer adds a sideways scroll bar.
* **Labeler:** **Keypoints** and **Multiview tools** fold open and closed. The help button sits next to **Multiview tools**.

Tests: `test_create_and_update_reject_exactly_one_camera_view` (one view rejected; none and two accepted); `project-settings.component.spec.ts` (one camera view disables Save); `test_get_global_context_reports_ffmpeg_and_windows`; `test_save_mvframe_rejects_keypoint_missing_from_columns` (mismatched keypoint is not written); `test_save_mvframe_skips_blank_unlabeled_sidecar_lines` (blank unlabeled sidecar does not break save); `test_cached_ok_is_dropped_when_the_label_file_changes` (a broken label CSV is not shown as OK from the cache); `test_cached_all_intra_is_dropped_when_the_video_changes` (a replaced video is not treated as all-intra from the cache); `test_extract_frames_rejects_incomplete_session_views` (a session missing a camera is not extracted); `test_extract_frames_rejects_frame_already_in_label_csv` (a frame already in the label file is not queued again).

### [2.4.2.2] — 2026-10-12

* **Project delete:** Permanently deleting files requires typing the project name and refuses protected directories (home, the server working directory, `~/.lightning-pose`, or a path that contains another project). Removing a project from the list without deleting files is unchanged.

**File Manager**

* **Screen:** **File Manager** is in the top screen list only (`/project/<key>/files`). It is not a card on the project home screen. The page has five panels: **Label Data (CSV)**, **Videos**, **Labeled Image Folders**, **Models**, and **Camera Calibration**. Each panel starts with a collapsed **Help** chip.
* **Videos:** **Video directories (`videos*/`)** sits above the folder checkboxes. Unchecked folders stay on disk and are left out of the app until it restarts. **Add Video** opens Import Session. **Check** and **Process** still convert videos to all-intra in place.
* **Adding files:** **Add Label File** and **Add Model** copy into the project and leave an existing file or folder unchanged. **Add Calibration** asks for a project file or session files. A project file is renamed to `calibration.toml`. A session file is copied into `calibrations/`. If that destination already exists, the dialog asks before replacing it. On a single-view project, Camera Calibration says it is not used and the rest of that panel is disabled.
* **Buttons:** The **Add** button is green and is the leftmost button on its row. The other File Manager buttons are blue. **Delete Selected** is red and requires typing the model path.

**Labeler**

* **Frame actions:** **Save**, **Save and next**, **Next →**, and **Revert changes ↫** stack in one column and use the blue button. **Next** opens the next frame in the combined list without saving. **Revert** restores a labeled frame, or clears an unlabeled frame and leaves it in **Remaining frames to label**. Both remove-frame actions are the red trash icon.
* **Multiview tools:** **Load Calibration**, then **Refine calibration**, then **Project keypoints to all views**. The first two are blue. **Load Calibration** uses the same project-or-session choice, and asks before replacing an existing file.
* **Label files:** A pandas scorer suffix such as `.1` is ignored when deciding whether a CSV is a label file, so those files show up in the Labeler and Viewer.

**Buttons**

* Text buttons use the existing soft green, blue, and red. Green opens another screen or dialog, or writes files, except for the blue Labeler and Models actions noted above. The selected page in Project settings and model creation is a darker fill with no outline.

Tests: `test_import_label_and_model_copy_without_overwrite` and `test_import_calibration_creates_folder_and_copies_toml` (copy without overwrite); `test_import_calibration_project_file_and_overwrite` (project `calibration.toml` and overwrite); `test_find_label_files_logic` (pandas scorer suffix); `test_delete_model_requires_typed_path_and_stays_inside_model_dir`; `file-listing.spec.ts` (**Validate All** keeps list order); `frame.model.spec.ts` and `labeler-page.component.spec.ts` (revert and next frame).

### [2.4.2.1] — 2026-09-29

**Skeleton**

* **Project settings:** New **Skeleton** tab (and the same step in the create-project wizard) to add and remove bones as pairs of keypoint names. The list is saved only in `<data_dir>/project.yaml` under `skeleton:`; display toggles and styling stay in Labeler/Viewer view options (`localStorage`), not in the yaml.
* **Validation:** One shared rule set for Settings, Labeler, and Viewer (unknown or duplicate keypoints, duplicate pairs, wrong shape, and so on). Invalid definitions show red errors in Settings; the server rejects a bad save; Labeler and Viewer do not draw bones until the definition is valid. Projects with no `skeleton` key behave as before (no bones).
* **Labeler and Viewer:** Valid bones render as blue SVG segments behind keypoint dots and labels, scaled with zoom. **View options** add **Show skeleton**, **Bone thickness** (0–5 px, default 2, step 0.05), and **Bone opacity** (0–1).

Tests: `app_server/tests/routes/test_project.py` (yaml round-trip, reject invalid save, project without `skeleton` key); `skeleton-validity.spec.ts` (rule catalog); `project-skeleton.component.spec.ts` (settings add/remove and errors); `skeleton-bones.spec.ts`, `skeleton-overlay.component.spec.ts`, `keypoint-container.component.spec.ts`, `skeleton-view-options.component.spec.ts` (geometry, stroke, z-order, sliders).

**Viewer**

* **Transport bar:** Frame seek uses a DaisyUI `range` slider (max aligned to the last frame, not duration overflow). An info icon opens a tooltip: typed frame and time entry, then the keyboard shortcut list. Previous/next frame buttons document **Shift+click** for ±10 frames (matching Shift+arrow). Clicking the current/total time readout focuses the time field for editing.

Tests: `video-player-controls.component.spec.ts` (slider bounds, Shift+click, typed frame/time, help copy); `video-player-keyboard.spec.ts` (shortcut → action map); `video-player-state.spec.ts` (seek, step, playback rate).

**Development**

* **`CONTRIBUTING.md`:** Node version, honcho vs `litpose run_app` / `build_ui.sh`, and DaisyUI + Storybook workflow for UI work. Lightning Studio–specific setup remains in `DEV.md`.
* **`AGENTS.md`:** UI component boundaries and keeping specs in sync when changing the web UI.
* **`DEV.md`:** Documents app version `X.Y.Z.W` and `.dev0` pre-release versions in `app_server/pyproject.toml`.

### [2.4.2.0] — 2026-09-21

**Version alignment**

* Align the app version with lightning-pose 2.4.2 (first app increment for this LP version).

**New Features**

* **Viewer transport controls:** Frame step (±1 and ±10 via Shift+arrow or Shift+click), jump to start/end, and slow-motion playback (1× down to 1/16×).
* **Viewer keyboard shortcuts:** Play/pause, stepping, and seek shortcuts; keypoint overlays stay aligned with video during seeks.
* **Viewer help:** Shortcut cheat sheet on a help control on the transport bar.

**Development**

* Split contributor/maintainer docs into `CONTRIBUTING.md` and `DEV.md` (replaces `development.md`); short-lived branches and PRs into `main`.
* Add `scripts/publish_github_release.sh` to tag and create GitHub Releases from `app_server/pyproject.toml` and `CHANGELOG.md` notes (PyPI publish still follows the existing release workflow).
* Move package build scripts to `scripts/build/` (`build_ui.sh`, `build_wheel.sh`).
* `Procfile.dev` uses the local Angular CLI from `web_ui/node_modules` so honcho does not require a global `ng`.
* Add `AGENTS.md` as the agent entry point; ignore `.cursor/` in the repo.

### [2.2.0.0] — 2026-05-20

**Extract Frames Robustness**

* Fixed a bug by adding data integrity checks to the extract frames process.

**Camera Calibration Support in Models**

* Models can now use camera calibration files to enable new 3D capabilities. Requires calibration files to be present.
  * **3D image augmentation:** Apply augmentations in 3D space across calibrated camera views.
  * **Multiview loss:** Add multiview geometric loss terms during training.

**Tunable Loss Log-Weights**

* Users can now tune the log weight of individual losses, including multiview loss and unsupervised losses.

### [2.0.8.4] — 2026-04-20

**Multiview EKS Model Support**

This release introduces support for **Ensemble Kalman Smoother (EKS)** for multiview projects. It uses ensemble variance and spatiotemporal constraints to produce better predictions in cases where views disagree due to occlusions or overconfident tracking errors.

* **Workflow:**
  * Create an EKS model from the Models page. Select base models trained with different random seeds. This just creates a directory with the member models.
  * Run inference on all sessions to get predictions that can be viewed in the Viewer
* **Seamless Integration:** EKS model predictions follow the standard model directory schema.
* **Chained Inference:** Running inference on an EKS model automatically triggers inference for all constituent member models.

**Limitations:** Currently the app does not yet support non-linear EKS and singleview EKS. You can run these manually and view the predictions in the viewer as long as the model directory schema matches the schema expected by the app.

**New "Run inference on all sessions" Flow:**

* **Replaces** old inference that only ran inference on newly uploaded videos.
* **Full coverage:** Automatically processes all new sessions and models, skipping already-processed sessions, to ensure maximum model coverage in the Viewer.
* **OOM Solution:** Dynamically reduces batch size to prevent CUDA Out-of-Memory errors.
* **Live Feedback:** Displays real-time terminal output with an option to cancel.

**Project management:**

* **Add existing project** from the homepage
* **Update existing project paths** from the homepage
* **New Directory picker UI** replaces plain text path inputs

**Other new features**

* **Global Task Indicator:** Animated indicator in the navbar when there is active training or inference going on.
* **Viewer > Upload session:** Added ability to "Upload a new session" from the viewer
* **Tensorboard Integration:** Model details page now includes a "Tensorboard" tab with a ready-to-copy --logdir command.
* **Viewer > videos all intra check:** Added a warning when viewer detects videos that are not transcoded to the Viewer requirement of every-frame-is-intra-frame. This happens normally during video import but users may manually add videos to the directory and should be aware of it.

**Bug Fixes**

* **Train/inference concurrency:** Enforce a limit of one active inference or training session at a time.
* **UI Status Polling:** Fixed a bug where models remained in PENDING status; the list now correctly refreshes every 2.5s to show TRAINING.
* **Path Persistence:** Added automatic repair of stale data_dir and video_dir paths in model configs when a project is relocated.
* **Video import normalization:** Normalize Pixel Aspect Ratio to 1:1
* **Video import singleview UX**: no longer has leaks of multiview UI
* **Video import session completeness validation**: no longer allows importing sessions with some views missing

### [2.0.8.3] — 2026-04-08

* Add viewer warning if video framerate or duration is inconsistent across views
* Fix 2.0.8.2 fps calculation
* Fix message in create model dialog about base 

### [2.0.8.2] — 2026-04-08

* Add ffprobe debug info to each video tile in the viewer.
* Fix 2.0.8.1 bug when multiview videos had different sizes

### [2.0.8.1] — 2026-04-08

(Yanked, do not use)

* Fix viewer bug impacting accuracy of keypoint placement in rare scenarios.

### [2.0.8.0] — 2026-04-07

* Redesigned Home page with a responsive project grid and rich project statistics (https://github.com/paninski-lab/lightning-pose-app/pull/65)
* Added project deletion: unregister vs. full delete (https://github.com/paninski-lab/lightning-pose-app/pull/65)
* Updated dropdown component: darker background, Popover API, fixed Actions button in models (https://github.com/paninski-lab/lightning-pose-app/pull/65)
* Added informational tooltips about file paths used in app: projects, labels, sessions (https://github.com/paninski-lab/lightning-pose-app/pull/73)
* Refined single-view labeler experience by hiding 'unknown' view (https://github.com/paninski-lab/lightning-pose-app/pull/73)
* Restored keypoint name tooltips in labeler and added keypoint label font size slider (https://github.com/paninski-lab/lightning-pose-app/pull/74)

### [2.0.7.1] — 2026-03-17

* Refined labeler UX Fixed dragging off-center behavior, fixed subpixel rendering, and added keypoint text
  labels (https://github.com/paninski-lab/lightning-pose-app/pull/61)
* Added keypoint opacity and size controls to the labeler (https://github.com/paninski-lab/lightning-pose-app/pull/61)
* Added tooltips for data and model directories on project
  hover (https://github.com/paninski-lab/lightning-pose-app/pull/62)
* Added likelihood threshold control in viewer (https://github.com/paninski-lab/lightning-pose-app/pull/62)
* Improved display of calibration file information (https://github.com/paninski-lab/lightning-pose-app/pull/62)

### [2.0.7.0] — 2026-02-26

* Added slider for video tile size in viewer
* Improved speed of loading label files and sessions lists by @hummuscience in https://github.com/paninski-lab/lightning-pose-app/pull/55
* Improved robustness of model creation date by @hummuscience in https://github.com/paninski-lab/lightning-pose-app/pull/55
* Fixed bug with saving empty labeling queue in https://github.com/paninski-lab/lightning-pose-app/pull/58

### [2.0.5.4] — 2026-02-17

**Added:**

* Ability to resize left pane in Viewer, Labeler

**Bugs Fixed:**

* Labeled frames duplicated in unlabeled frames queue (https://github.com/paninski-lab/lightning-pose-app/issues/51)

### [2.0.5.3] — 2026-02-10

Update (2026-02-17): This version introduced a bug https://github.com/paninski-lab/lightning-pose-app/issues/51 that was
resolved in the next version, 2.0.5.4

**Added:**

* Extract frame from Viewer feature
    * You can now mark frames for labeling from the viewer, including the model's predictions on that frame.
* Remove frame from Label File or Label Queue feature
* Labeler View Options
    * See temporal context of frame (+/- 2 frames)
    * Image Brightness and Contrast slider

**Behind the scenes**

* Icons are now embedded in the app instead of CDN-hosted, so they can render locally without internet.
* Upgraded Angular from v20 to v21

### [2.0.5.2] — 2026-02-04

**Added**

* **Bundle Adjustment**
    * Preview calibration before saving
    * Adjust extrinsics only by default, other algorithm improvements
* **Model Management**
    * Support for deleting and renaming models from the models table
    * Auto-open model logs after creation
* **Misc**
    * Added in-browser recommendation to use Chrome
    * Added release notes link in upgrade check

---

### [2.0.5.1] — 2026-01-22

**Added**
* Extract frames: Manual frame selection. You can now specify a comma-separated list of frame indices to extract from a video.
* Support for uploading AVI files

**Fixed**
* Some usability quirks in the scroll-to-zoom viewports. 

---

### [2.0.5.0] — 2026-01-13

**Initial Release**
