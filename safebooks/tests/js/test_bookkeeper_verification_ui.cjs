const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.resolve(__dirname, '../../../static/js/bookkeeper_verification_ui.js'), 'utf8');
const makeNode = () => ({value:'',textContent:'',hidden:false,disabled:false,handlers:{},addEventListener(type, fn){this.handlers[type]=fn;},focus(){this.focused=true;},click(){this.clicked=true;},removeAttribute(name){delete this[name];}});
const ids=['verificationProofForm','verificationDocumentType','verificationOtherDocument','verificationDocumentName','verificationProofFile','verificationTakePhoto','verificationChooseFile','verificationCameraPanel','verificationCameraVideo','verificationCameraStatus','verificationCapturePhoto','verificationCancelCamera','verificationDocumentPreview','verificationPhotoPreview','verificationSelectedFile','verificationPreviewHint','verificationSelectionError','verificationPrivacyConsent','verificationClearSelection','verificationSubmitProof','verificationSubmissionNotice','verificationProofStatus','verificationSavedDocument','verificationSavedProof'];
const noticeVersion='draft-1';
const confirmedReceipt={notice_version:noticeVersion,accepted_at:'2026-12-22T00:00:00+00:00'};
function setup(saved=null, response={ok:true,status:200,json:async()=>({ok:true,proof:{revision:'saved-revision',download_url:'/api/verification/proof/saved-revision/'},privacy_receipt:confirmedReceipt})}, resubmission=false, options={}) {
 const nodes=Object.fromEntries(ids.map(id=>[id,makeNode()]));
 const form=nodes.verificationProofForm;
 form.getAttribute=()=>'/api/verification/proof/'; form.reportValidity=()=>true;
 form.dataset=resubmission ? {resubmission:'true'} : {};
 nodes.verificationSavedProof.textContent=JSON.stringify(saved);
 nodes.verificationPrivacyConsent.dataset={noticeVersion};
 const file=nodes.verificationProofFile;
 file.files=[];
 Object.defineProperty(file,'value',{get(){return this.fileValue||'';},set(v){this.fileValue=v;if(!v)this.files=[];}});
 nodes.verificationCameraPanel.hidden=true;
 nodes.verificationCameraVideo.videoWidth=1920;
 nodes.verificationCameraVideo.videoHeight=1080;
 nodes.verificationCameraVideo.play=options.play|| (async()=>{});
 const mediaRequests=[], tracks=[], windowHandlers={}, documentHandlers={};
 const makeStream=()=>{
  const track={...makeNode(),stopped:false,stop(){this.stopped=true;}};
  tracks.push(track);
  return {getTracks:()=>[track]};
 };
 const navigator={mediaDevices:options.unavailable?undefined:{getUserMedia:async constraints=>{
  mediaRequests.push(constraints);
  if(options.getUserMedia)return options.getUserMedia(makeStream);
  return makeStream();
 }}};
 const canvas={getContext:()=>({drawImage(){}}),toBlob(callback){
  if(options.toBlob)options.toBlob(callback);
  else callback({size:100,type:'image/jpeg'});
 }};
 class TestFile {constructor(parts,name,options){this.size=parts[0].size;this.name=name;this.type=options.type;}}
 const calls=[], revoked=[]; let reloads=0, previewNumber=0;
 class Data extends Map {constructor(){super();this.set('document',file.files[0]);}}
 const document={hidden:false,getElementById:id=>nodes[id],createElement:tag=>{assert.equal(tag,'canvas');return canvas;},addEventListener(type,handler){documentHandlers[type]=handler;}};
 vm.runInNewContext(source,{document, navigator, File:TestFile, FormData:Data, window:{location:{reload(){reloads++;}},addEventListener(type,handler){windowHandlers[type]=handler;}},
   URL:{createObjectURL(){return `blob:preview-${++previewNumber}`;},revokeObjectURL(url){revoked.push(url);}},
   fetch:async(url,options)=>{calls.push({url,options});if(response instanceof Error)throw response;return response;},
   localStorage:{setItem(){throw new Error('Must not persist private selections in browser storage');}}});
 const acceptPrivacy=()=>{nodes.verificationPrivacyConsent.checked=true;nodes.verificationPrivacyConsent.handlers.change();};
 const select=(document={name:'proof.png',size:100},consent=true)=>{nodes.verificationDocumentType.value='business_permit';file.files=[document];file.handlers.change();if(consent)acceptPrivacy();};
 return {nodes,calls,revoked,select,acceptPrivacy,mediaRequests,tracks,windowHandlers,hidePage(){document.hidden=true;documentHandlers.visibilitychange();},submit:()=>form.handlers.submit({preventDefault(){}}),reloads:()=>reloads};
}
(async()=>{
 let test=setup(); const n=test.nodes;
 assert(n.verificationSubmitProof.disabled); assert(n.verificationOtherDocument.hidden);
 n.verificationDocumentType.value='other';n.verificationDocumentType.handlers.change();assert(!n.verificationOtherDocument.hidden);assert(n.verificationDocumentName.required);
 n.verificationDocumentName.value='Experience letter';n.verificationProofFile.files=[{name:'letter.pdf',size:100}];n.verificationProofFile.handlers.change();n.verificationDocumentName.handlers.input();assert(n.verificationSubmitProof.disabled);test.acceptPrivacy();assert(!n.verificationSubmitProof.disabled);
 n.verificationClearSelection.handlers.click();assert(n.verificationDocumentType.focused);assert(n.verificationSubmitProof.disabled);assert.equal(n.verificationProofFile.files.length,0);
 test.select(); await test.submit();assert.equal(test.calls.length,1);assert.equal(test.calls[0].options.body.get('revision'),'');assert.equal(test.calls[0].options.body.get('privacy_consent'),'true');assert.equal(test.calls[0].options.body.get('privacy_notice_version'),noticeVersion);assert.equal(n.verificationProofStatus.textContent,'Submitted');assert(n.verificationDocumentPreview.hidden);
 test=setup({revision:'old'});test.select();await test.submit();assert.equal(test.calls[0].options.body.get('revision'),'old');
 test=setup({revision:'old'},undefined,true);test.select();await test.submit();assert.equal(test.reloads(),1,'Reload the rejected page after confirmed resubmission');
 test=setup({revision:'old'},{ok:false,status:400,json:async()=>({ok:false,message:'Choose a readable file'})},true);test.select();await test.submit();assert.equal(test.reloads(),0);assert(!test.nodes.verificationDocumentPreview.hidden);
 for(const response of [new Error('offline'),{ok:false,status:503,json:async()=>({ok:false,message:'Reload to check'})},{ok:true,status:200,json:async()=>({ok:true})}]){
  test=setup(null,response);test.select();await test.submit();assert.equal(test.calls.length,1);assert(!test.nodes.verificationDocumentPreview.hidden);assert(test.nodes.verificationSubmitProof.disabled);await test.submit();assert.equal(test.calls.length,1,'Unknown writes must not retry');
 }
 for(const receipt of [undefined,{notice_version:'old-notice',accepted_at:confirmedReceipt.accepted_at},{notice_version:noticeVersion,accepted_at:'invalid'}]){
  test=setup(null,{ok:true,status:200,json:async()=>({ok:true,proof:{revision:'saved-revision',download_url:'/proof/'},privacy_receipt:receipt})});test.select();await test.submit();assert(test.nodes.verificationSubmitProof.disabled);assert(!test.nodes.verificationDocumentPreview.hidden);assert(test.nodes.verificationPrivacyConsent.checked);await test.submit();assert.equal(test.calls.length,1);
 }
 test=setup(null,{ok:false,status:400,json:async()=>({ok:false,message:'Choose a readable file'})});test.select();await test.submit();assert(!test.nodes.verificationSubmitProof.disabled);assert(!test.nodes.verificationDocumentPreview.hidden);
 test=setup();test.select({name:'large.jpg',size:6*1024*1024});await test.submit();assert.equal(test.calls.length,0);assert(!test.nodes.verificationSelectionError.hidden);
 test=setup();const p=test.nodes;
 assert.equal(test.mediaRequests.length,0,'Camera must stay off until requested');
 p.verificationChooseFile.handlers.click();assert(p.verificationProofFile.clicked);
 p.verificationDocumentType.value='business_permit';p.verificationDocumentType.handlers.change();
 await p.verificationTakePhoto.handlers.click();
 assert.equal(test.mediaRequests[0].audio,false);assert.equal(test.mediaRequests[0].video.facingMode.ideal,'environment');
 assert(!p.verificationCameraPanel.hidden);assert(!p.verificationCapturePhoto.disabled);assert(p.verificationSubmitProof.disabled);
 await p.verificationCapturePhoto.handlers.click();
 assert(test.tracks[0].stopped);assert(p.verificationCameraPanel.hidden);assert.equal(test.calls.length,0,'Capture must not submit');
 assert.equal(p.verificationSelectedFile.textContent,'captured-proof.jpg');assert(!p.verificationPhotoPreview.hidden);
 await p.verificationTakePhoto.handlers.click();p.verificationCancelCamera.handlers.click();
 assert(test.tracks[1].stopped);assert.equal(p.verificationSelectedFile.textContent,'captured-proof.jpg','Cancelling retake preserves photo');
 test.select({name:'invalid.heic',size:100});assert.equal(p.verificationSelectedFile.textContent,'captured-proof.jpg');assert(!p.verificationSelectionError.hidden);
 await p.verificationTakePhoto.handlers.click();await p.verificationCapturePhoto.handlers.click();assert.deepEqual(test.revoked,['blob:preview-1']);
 const pdf={name:'document.pdf',size:100};test.select(pdf);assert(p.verificationPhotoPreview.hidden);assert.equal(p.verificationSelectedFile.textContent,'document.pdf');
 await p.verificationTakePhoto.handlers.click();await p.verificationCapturePhoto.handlers.click();assert(p.verificationSubmitProof.disabled);await test.submit();assert.equal(test.calls.length,0);test.acceptPrivacy();await test.submit();
 assert.equal(test.calls[0].options.body.get('document').name,'captured-proof.jpg');assert(p.verificationDocumentPreview.hidden);assert.equal(test.revoked.length,3);
 test=setup(null,undefined,false,{unavailable:true});await test.nodes.verificationTakePhoto.handlers.click();
 assert(test.nodes.verificationCameraPanel.hidden);assert(!test.nodes.verificationSelectionError.hidden);assert(!test.nodes.verificationProofFile.clicked);
 test=setup(null,undefined,false,{getUserMedia:async()=>{const error=new Error('denied');error.name='NotAllowedError';throw error;}});
 test.select();await test.nodes.verificationTakePhoto.handlers.click();assert(test.nodes.verificationCameraPanel.hidden);assert.match(test.nodes.verificationSelectionError.textContent,/blocked/);assert(!test.nodes.verificationSubmitProof.disabled);
 let resolvePermission;
 test=setup(null,undefined,false,{getUserMedia:makeStream=>new Promise(resolve=>{resolvePermission=()=>resolve(makeStream());})});
 const opening=test.nodes.verificationTakePhoto.handlers.click();test.nodes.verificationCancelCamera.handlers.click();resolvePermission();await opening;
 assert(test.tracks[0].stopped,'Late permission must not restart the camera');assert(test.nodes.verificationCameraPanel.hidden);
 let completeEncoding;
 test=setup(null,undefined,false,{toBlob:callback=>{completeEncoding=callback;}});test.select();await test.nodes.verificationTakePhoto.handlers.click();
 const capturing=test.nodes.verificationCapturePhoto.handlers.click();test.nodes.verificationCancelCamera.handlers.click();completeEncoding({size:100,type:'image/jpeg'});await capturing;
 assert.equal(test.nodes.verificationSelectedFile.textContent,'proof.png','Cancelled capture must not replace draft');
 test=setup();await test.nodes.verificationTakePhoto.handlers.click();test.windowHandlers.pagehide();assert(test.tracks[0].stopped);assert(test.nodes.verificationCameraPanel.hidden);
 test=setup();test.select();await test.nodes.verificationTakePhoto.handlers.click();test.hidePage();assert(test.tracks[0].stopped);assert(test.nodes.verificationCameraPanel.hidden);assert(test.nodes.verificationPrivacyConsent.checked);assert.equal(test.nodes.verificationSelectedFile.textContent,'proof.png');
 let grantWhileHidden;
 test=setup(null,undefined,false,{getUserMedia:makeStream=>new Promise(resolve=>{grantWhileHidden=()=>resolve(makeStream());})});
 const lateGrant=test.nodes.verificationTakePhoto.handlers.click();test.hidePage();grantWhileHidden();await lateGrant;assert(test.tracks[0].stopped);assert(test.nodes.verificationCameraPanel.hidden);
 test=setup();test.select();await test.nodes.verificationTakePhoto.handlers.click();test.nodes.verificationChooseFile.handlers.click();assert(test.tracks[0].stopped);assert(test.nodes.verificationProofFile.clicked);assert.equal(test.nodes.verificationSelectedFile.textContent,'proof.png');
 test=setup();await test.nodes.verificationTakePhoto.handlers.click();test.tracks[0].handlers.ended();assert(test.nodes.verificationCameraPanel.hidden);assert.match(test.nodes.verificationSelectionError.textContent,/stopped/);
 test=setup(null,undefined,false,{play:async()=>{throw new Error('preview failed');}});await test.nodes.verificationTakePhoto.handlers.click();assert(test.tracks[0].stopped);assert(test.nodes.verificationCameraPanel.hidden);
 test=setup(null,undefined,false,{toBlob:callback=>callback(null)});await test.nodes.verificationTakePhoto.handlers.click();await test.nodes.verificationCapturePhoto.handlers.click();assert(!test.nodes.verificationCapturePhoto.disabled);assert.match(test.nodes.verificationCameraStatus.textContent,/could not be captured/);assert.equal(test.calls.length,0);test.nodes.verificationCancelCamera.handlers.click();assert(test.tracks[0].stopped);
 test=setup();test.select({name:'proof.png',size:100},false);assert(test.nodes.verificationSubmitProof.disabled);await test.submit();assert.equal(test.calls.length,0);test.acceptPrivacy();assert(!test.nodes.verificationSubmitProof.disabled);test.nodes.verificationPrivacyConsent.checked=false;test.nodes.verificationPrivacyConsent.handlers.change();assert(test.nodes.verificationSubmitProof.disabled);test.acceptPrivacy();test.select({name:'replacement.jpg',size:100},false);assert(!test.nodes.verificationPrivacyConsent.checked);assert(test.nodes.verificationSubmitProof.disabled);
 vm.runInNewContext(source,{document:{getElementById:()=>null}});
 console.log('Proof and live camera checks passed: capture, cancellation, permission failure, stream cleanup, file selection, revision, confirmed and unknown writes.');
})().catch(e=>{console.error(e);process.exitCode=1;});
