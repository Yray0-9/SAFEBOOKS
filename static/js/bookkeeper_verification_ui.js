(() => {
    const get = id => document.getElementById(id);
    const form = get("verificationProofForm"), type = get("verificationDocumentType");
    const other = get("verificationOtherDocument"), name = get("verificationDocumentName");
    const file = get("verificationProofFile"), clear = get("verificationClearSelection"), submit = get("verificationSubmitProof");
    const takePhoto = get("verificationTakePhoto"), chooseFile = get("verificationChooseFile");
    const cameraPanel = get("verificationCameraPanel"), cameraVideo = get("verificationCameraVideo"), cameraStatus = get("verificationCameraStatus");
    const capturePhoto = get("verificationCapturePhoto"), cancelCamera = get("verificationCancelCamera");
    const preview = get("verificationDocumentPreview"), photo = get("verificationPhotoPreview"), selectedName = get("verificationSelectedFile");
    const previewHint = get("verificationPreviewHint"), selectionError = get("verificationSelectionError");
    const privacyConsent = get("verificationPrivacyConsent");
    const notice = get("verificationSubmissionNotice"), status = get("verificationProofStatus"), savedLink = get("verificationSavedDocument");
    if (![form, type, other, name, file, takePhoto, chooseFile, cameraPanel, cameraVideo, cameraStatus, capturePhoto, cancelCamera, preview, photo, selectedName, previewHint,
        selectionError, privacyConsent, clear, submit, notice, status, savedLink].every(Boolean)) return;
    const maxDocumentBytes = 5 * 1024 * 1024;
    let saved = null, busy = false, uncertain = false;
    let selectedDocument = null, previewUrl = null;
    let cameraStream = null, cameraRequest = 0;
    try { saved = JSON.parse(get("verificationSavedProof").textContent); } catch (_) { uncertain = true; }

    const showSelectionError = message => {
        selectionError.textContent = message;
        selectionError.hidden = !message;
    };

    const releasePreview = () => {
        photo.hidden = true;
        photo.removeAttribute("src");
        previewHint.hidden = true;
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = null;
    };

    const clearDocument = () => {
        selectedDocument = null;
        file.value = "";
        privacyConsent.checked = false;
        releasePreview();
        selectedName.textContent = "";
        preview.hidden = true;
        showSelectionError("");
    };

    const update = () => {
        other.hidden = type.value !== "other";
        name.disabled = other.hidden || busy;
        name.required = !other.hidden;
        type.disabled = file.disabled = chooseFile.disabled = busy;
        takePhoto.disabled = busy || !cameraPanel.hidden;
        privacyConsent.disabled = busy;
        clear.hidden = !type.value && !selectedDocument && !name.value;
        clear.disabled = busy;
        submit.textContent = busy ? "Submitting…" : saved ? "Replace proof" : "Submit proof";
        submit.disabled = busy || uncertain || !cameraPanel.hidden || !type.value || !selectedDocument || !privacyConsent.checked || (!other.hidden && !name.value.trim());
    };

    const selectDocument = candidate => {
        if (!candidate || busy) return;
        const isImage = /\.(jpe?g|png)$/i.test(candidate.name);
        if (!isImage && !/\.pdf$/i.test(candidate.name)) {
            showSelectionError("Choose a JPG, PNG or PDF file."
                + (selectedDocument ? " Your previous selection is unchanged." : ""));
            return;
        }
        if (!candidate.size || candidate.size > maxDocumentBytes) {
            showSelectionError("Choose a document up to 5 MB."
                + (selectedDocument ? " Your previous selection is unchanged." : ""));
            return;
        }
        releasePreview();
        selectedDocument = candidate;
        privacyConsent.checked = false;
        selectedName.textContent = candidate.name;
        preview.hidden = false;
        showSelectionError("");
        if (isImage) {
            try {
                previewUrl = URL.createObjectURL(candidate);
                photo.src = previewUrl;
                photo.hidden = false;
                previewHint.hidden = false;
            } catch (_) {
                releasePreview();
                showSelectionError("The photo preview is unavailable. Choose a readable photo if needed.");
            }
        }
        update();
    };

    const closeCamera = (restoreFocus = false) => {
        // A permission request or JPEG encoding callback may finish after cancellation.
        cameraRequest++;
        cameraPanel.hidden = true;
        capturePhoto.disabled = true;
        cameraVideo.hidden = true;
        if (cameraStream) cameraStream.getTracks().forEach(track => track.stop());
        cameraStream = null;
        cameraVideo.srcObject = null;
        cameraStatus.textContent = "";
        update();
        if (restoreFocus) takePhoto.focus();
    };

    takePhoto.addEventListener("click", async () => {
        if (busy || !cameraPanel.hidden) return;
        if (!navigator.mediaDevices?.getUserMedia) {
            showSelectionError("Live camera access requires HTTPS or localhost and a supported browser. You can still use Choose File.");
            return;
        }
        const request = ++cameraRequest;
        showSelectionError("");
        cameraPanel.hidden = false;
        capturePhoto.disabled = true;
        cameraStatus.textContent = "Waiting for camera access…";
        update();
        cancelCamera.focus();
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: false,
                video: { facingMode: { ideal: "environment" }, width: { ideal: 2560 }, height: { ideal: 1440 } },
            });
            if (request !== cameraRequest) {
                stream.getTracks().forEach(track => track.stop());
                return;
            }
            if (document.hidden) {
                stream.getTracks().forEach(track => track.stop());
                closeCamera();
                return;
            }
            cameraStream = stream;
            stream.getTracks().forEach(track => track.addEventListener("ended", () => {
                if (request !== cameraRequest) return;
                closeCamera(true);
                showSelectionError("The camera stopped. Try Take Photo again or use Choose File.");
            }));
            cameraVideo.srcObject = stream;
            cameraVideo.hidden = false;
            await cameraVideo.play();
            if (request !== cameraRequest) return;
            if (!cameraVideo.videoWidth || !cameraVideo.videoHeight) throw new Error("Camera preview unavailable");
            cameraStatus.textContent = "Position your document in view, then capture the photo.";
            capturePhoto.disabled = false;
            if (document.activeElement === cancelCamera) capturePhoto.focus();
        } catch (error) {
            if (request !== cameraRequest) return;
            closeCamera(true);
            const denied = error.name === "NotAllowedError" || error.name === "SecurityError";
            showSelectionError(denied
                ? "Camera access was blocked. Allow camera access in your browser settings and try again, or use Choose File."
                : "The camera could not be opened. Check that it is connected and available, or use Choose File.");
        }
    });

    capturePhoto.addEventListener("click", async () => {
        if (!cameraStream || capturePhoto.disabled || !cameraVideo.videoWidth || !cameraVideo.videoHeight) return;
        const request = cameraRequest;
        capturePhoto.disabled = true;
        cameraStatus.textContent = "Preparing photo…";
        try {
            const canvas = document.createElement("canvas");
            // Preserve the frame's proportions and bound the output within the server's image limits.
            const scale = Math.min(1, 3200 / Math.max(cameraVideo.videoWidth, cameraVideo.videoHeight));
            canvas.width = Math.round(cameraVideo.videoWidth * scale);
            canvas.height = Math.round(cameraVideo.videoHeight * scale);
            canvas.getContext("2d").drawImage(cameraVideo, 0, 0, canvas.width, canvas.height);
            let blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.92));
            if (request !== cameraRequest) return;
            if (blob?.size > maxDocumentBytes) {
                blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.78));
            }
            if (request !== cameraRequest) return;
            if (!blob?.size || !["image/jpeg", "image/png"].includes(blob.type)) throw new Error("Photo encoding failed");
            if (blob.size > maxDocumentBytes) {
                cameraStatus.textContent = "The photo exceeds 5 MB. Try capturing it again or use Choose File.";
                capturePhoto.disabled = false;
                return;
            }
            const extension = blob.type === "image/png" ? "png" : "jpg";
            const capturedDocument = new File([blob], `captured-proof.${extension}`, { type: blob.type });
            closeCamera(true);
            selectDocument(capturedDocument);
        } catch (_) {
            if (request !== cameraRequest) return;
            cameraStatus.textContent = "The photo could not be captured. Please try again or use Choose File.";
            capturePhoto.disabled = false;
        }
    });

    cancelCamera.addEventListener("click", () => closeCamera(true));
    window.addEventListener("pagehide", () => closeCamera());
    document.addEventListener("visibilitychange", () => {
        if (document.hidden && cameraStream) closeCamera();
    });
    chooseFile.addEventListener("click", () => {
        if (!cameraPanel.hidden) closeCamera();
        file.click();
    });
    file.addEventListener("change", () => {
        const candidate = file.files[0];
        // Keep the selected File in memory so cancelling a picker preserves the draft.
        file.value = "";
        selectDocument(candidate);
    });
    photo.addEventListener("error", () => {
        if (!previewUrl) return;
        releasePreview();
        showSelectionError("The photo preview is unavailable. Choose a readable photo if needed.");
    });
    type.addEventListener("change", update);
    name.addEventListener("input", update);
    privacyConsent.addEventListener("change", update);
    clear.addEventListener("click", () => {
        if (!cameraPanel.hidden) closeCamera();
        type.value = name.value = "";
        clearDocument();
        update(); type.focus();
    });
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (busy || uncertain || !cameraPanel.hidden || !form.reportValidity() || !privacyConsent.checked) return;
        if (!selectedDocument || selectedDocument.size > maxDocumentBytes) {
            notice.textContent = "Choose one JPG, PNG or PDF up to 5 MB.";
            return;
        }
        const data = new FormData(form);
        data.set("document", selectedDocument);
        data.set("revision", saved ? saved.revision : "");
        const noticeVersion = privacyConsent.dataset.noticeVersion;
        data.set("privacy_consent", "true");
        data.set("privacy_notice_version", noticeVersion);
        busy = true; update(); notice.textContent = "Submitting proof…";
        let responseStatus = 0;
        try {
            const response = await fetch(form.getAttribute("action"), {
                method: "POST", body: data, credentials: "same-origin", headers: { Accept: "application/json" },
            });
            responseStatus = response.status;
            const result = await response.json();
            if (!response.ok || !result.ok) {
                uncertain = response.status >= 500 || response.status === 409;
                notice.textContent = result.message || "Submission was not confirmed. Reload to check its status.";
                return;
            }
            if (!result.proof || !result.proof.revision || !result.proof.download_url) throw new Error("Unconfirmed response");
            if (result.privacy_receipt?.notice_version !== noticeVersion || !Number.isFinite(Date.parse(result.privacy_receipt?.accepted_at))) {
                throw new Error("Unconfirmed privacy receipt");
            }
            saved = result.proof;
            status.textContent = "Submitted";
            savedLink.href = saved.download_url; savedLink.hidden = false;
            notice.textContent = "Proof submitted for admin review. A new submission replaces it.";
            type.value = name.value = "";
            clearDocument();
            if (form.dataset?.resubmission === "true") {
                window.location.reload();
            }
        } catch (_) {
            console.warn(`Proof submission could not be confirmed (HTTP ${responseStatus}).`);
            uncertain = true;
            notice.textContent = "Submission was not confirmed. Reload to check its status before trying again.";
        } finally { busy = false; update(); }
    });
    update();
})();
