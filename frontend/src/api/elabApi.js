import axios from 'axios';
import { blobToBase64 } from '../utils/llmImages';
import { rethrowBlobError } from './blobErrors.js';

// A new connection gets its own ElabApi instance and its own status history.
var lastLLMStatus = new WeakMap();

function llmRequest(request) {
  return request.then(function (response) { return response.data; }, function (failure) {
    var response = failure.response;
    var data = response && response.data;
    var error = new Error(data && typeof data.detail === 'string' ? data.detail : 'AI request failed');
    error.code = data && data.code;
    error.args = data && data.args;
    error.status = response && response.status;
    throw error;
  });
}

export var llmAccountApi = {
  getLLMChoices(notices = false) {
    return llmRequest(axios.get(notices ? '/api/llm/choices?notices=1' : '/api/llm/choices'));
  },

  getLLMLoginState(id) {
    return llmRequest(axios.get('/api/llm/login/state', { params: { mouth_id: id } }));
  },

  getLLMLoginResult(handle, signal) {
    return llmRequest(axios.get('/api/llm/login/result', { params: { handle: handle }, timeout: 10000, signal }));
  },

  selectLLM(id) {
    return llmRequest(axios.put('/api/llm/choice', { id: id }));
  },

  selectLLMModel(id, model) {
    return llmRequest(axios.put('/api/llm/model', { mouth_id: id, model: model }));
  },

  startLLMLogin(id) {
    return llmRequest(axios.post('/api/llm/login/start', { mouth_id: id }));
  },

  finishLLMLogin(handle, code) {
    var body = { handle: handle };
    if (code !== undefined) body.code = code;
    return llmRequest(axios.post('/api/llm/login/finish', body));
  },

  cancelLLMLogin(handle) {
    return llmRequest(axios.post('/api/llm/login/cancel', { handle: handle }));
  }
};

/**
 * Path segment for an eLabFTW id. Ids come from the connected server's own
 * responses, so they are not trusted: only a plain positive integer is
 * accepted, which keeps a crafted id (one carrying "../", say) from steering
 * a request to another route of this app.
 */
function idSegment(id) {
  var s = String(id);
  if (!/^\d{1,18}$/.test(s)) throw new Error('Invalid eLabFTW id: ' + s.slice(0, 40));
  return s;
}

/** Call fn with the validated id segments, or reject (never throw) on a bad id. */
function withIds(ids, fn) {
  var segments;
  try { segments = ids.map(idSegment); } catch (e) { return Promise.reject(e); }
  return fn.apply(null, segments);
}

export class ElabApi {
  /**
   * @param {string} baseUrl - proxy base: '/api/elabftw' or '/api/proxy/{encoded_url}'
   *
   * No API key is handled here. Requests carry the login session cookie and
   * the backend attaches the eLabFTW Authorization header on the server from
   * the session's connected profile.
   */
  constructor(baseUrl) {
    var self = this;
    self.baseUrl = baseUrl.replace(/\/$/, ''); // Remove trailing slash

    // Determine the final base URL
    // baseUrl can be:
    // - /api/elabftw (local proxy)
    // - /api/proxy/{encoded_url} (external proxy)
    var finalBaseURL;
    if (baseUrl.indexOf('/api/elabftw') === 0) {
      // Local eLabFTW proxy
      finalBaseURL = '/api/elabftw/api/v2';
    } else if (baseUrl.indexOf('/api/proxy/') === 0) {
      // External eLabFTW proxy - append /api/v2 to the path
      finalBaseURL = baseUrl + '/api/v2';
    } else {
      // Fallback to local proxy
      finalBaseURL = '/api/elabftw/api/v2';
    }
    
    self.finalBaseURL = finalBaseURL;
    self.client = axios.create({
      baseURL: finalBaseURL,
      withCredentials: true,
      headers: {
        'Accept': 'application/json',
      },
    });

    // Last line of defence for every request made through this client: no
    // dot segments (plain or percent-encoded) in the path, so a value taken
    // from the server's data can never climb out of /api/v2/ into another
    // route of this app. The backend refuses such paths as well.
    self.client.interceptors.request.use(function (config) {
      var path = String(config.url || '');
      if (/(^|\/)\.\.?(\/|\?|$)/.test(path) || /[\\]/.test(path) || /%(2e|2f|5c)/i.test(path)) {
        return Promise.reject(new Error('Refused request path: ' + path.slice(0, 60)));
      }
      return config;
    });
  }

  /**
   * Verify credentials by fetching user info or config
   */
  checkAuth() {
    var self = this;
    return self.client.get('/experiments?limit=1')
      .then(function() {
        return true;
      })
      .catch(function(error) {
        console.error('Auth check failed:', error);
        throw error;
      });
  }

  /**
   * Get list of recent experiments (no server-side filtering)
   * @param {number} limit - Number of experiments to fetch
   * @param {number} offset - Offset for pagination
   */
  getExperiments(limit, offset) {
    var self = this;
    limit = limit || 100;
    offset = offset || 0;
    
    var params = { limit: limit, offset: offset, sort: 'date', direction: 'desc' };
    
    return self.client.get('/experiments', {
      params: params
    }).then(function(response) {
      // eLabFTW API v2 returns an array directly
      // Ensure we always return an array
      var data = response.data;
      if (Array.isArray(data)) {
        return data;
      } else if (data && Array.isArray(data.experiments)) {
        return data.experiments;
      } else {
        console.warn('Unexpected API response format:', data);
        return [];
      }
    });
  }

  /**
   * Get current user info
   */
  getCurrentUser() {
    var self = this;
    return self.client.get('/users/me').then(function(response) {
      return response.data;
    }).catch(function(err) {
      console.warn('Failed to fetch current user:', err);
      return null;
    });
  }

  /**
   * Get list of available tags for the team
   */
  getTags() {
    var self = this;
    // eLabFTW API v2: GET /api/v2/teams/current/tags
    return self.client.get('/teams/current/tags').then(function(response) {
      return response.data || [];
    }).catch(function(err) {
      console.warn('Failed to fetch tags:', err);
      return [];
    });
  }

  /**
   * Get list of available experiment categories (status)
   */
  getCategories() {
    var self = this;
    // eLabFTW API v2: GET /api/v2/teams/current/experiments_categories
    return self.client.get('/teams/current/experiments_categories').then(function(response) {
      return response.data || [];
    }).catch(function(err) {
      console.warn('Failed to fetch categories:', err);
      return [];
    });
  }

  /**
   * Upload a file to an experiment
   * @param {number} experimentId 
   * @param {File} file 
   */
  uploadFile(experimentId, file) {
    var self = this;
    var formData = new FormData();
    formData.append('file', file);
    // eLabFTW API v2: POST /experiments/{id}/uploads
    return withIds([experimentId], function (eid) {
      return self.client.post('/experiments/' + eid + '/uploads', formData, {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
      }).then(function(response) {
        return response.data;
      });
    });
  }

  /**
   * Update an experiment (e.g. its body). Every write to an experiment goes
   * through here so the id is validated like the reads.
   */
  patchExperiment(id, data) {
    var self = this;
    return withIds([id], function (eid) {
      return self.client.patch('/experiments/' + eid, data);
    });
  }

  /**
   * Get experiment details (including body)
   */
  getExperiment(id) {
    var self = this;
    return withIds([id], function (eid) {
      return self.client.get('/experiments/' + eid).then(function(response) {
        return response.data;
      });
    });
  }

  /**
   * Get uploads for an experiment
   */
  getUploads(id) {
    var self = this;
    return withIds([id], function (eid) {
      return self.client.get('/experiments/' + eid + '/uploads').then(function(response) {
        return response.data;
      });
    });
  }


  /**
   * Get upload file as blob (for displaying images with authentication)
   */
  getUploadBlob(experimentId, uploadId) {
    return this.getUploadBytes(experimentId, uploadId).then(function (blob) {
      return URL.createObjectURL(blob);
    });
  }

  getUploadBytes(experimentId, uploadId) {
    var self = this;
    return withIds([experimentId, uploadId], function (eid, uid) {
      return self.client.get('/experiments/' + eid + '/uploads/' + uid + '?format=binary', {
        responseType: 'blob'
      }).then(function(response) {
        return response.data;
      }, rethrowBlobError);
    });
  }

  /**
   * Get an upload's binary content as a base64 string (no data: prefix),
   * for sending to the vision model.
   */
  getUploadBase64(experimentId, uploadId) {
    return this.getUploadBytes(experimentId, uploadId).then(blobToBase64);
  }

  /**
   * Check whether the LLM (vision) feature is available.
   * Resolves to a status even when the check fails.
   */
  async getLLMStatus() {
    for (var attempt = 0; ; attempt++) {
      try {
        var response = await axios.get('/api/llm/status');
        lastLLMStatus.set(this, response.data);
        return response.data;
      } catch (failure) {
        var status = failure?.response?.status;
        var busy = status === 429;
        var unreachable = status == null || (status >= 500 && status < 600);
        if (!busy && !unreachable) {
          return { enabled: false, reason: 'error' };
        }
        if (attempt === 1) {
          return lastLLMStatus.get(this) || {
            enabled: false,
            reason: busy ? 'commands_busy' : 'llm_status_unreachable',
            transient: true
          };
        }
        await new Promise(function (resolve) { setTimeout(resolve, 1500); });
      }
    }
  }

  /**
   * Ask the vision model a question about one or more images.
   * @param {string} question
   * @param {string[]} images - base64-encoded images (no data: prefix)
   * @param {string} [model] - optional model override
   * @param {string} [uiLang] - UI language ('ja' or 'en')
   */
  askLLM(question, images, model, uiLang) {
    return llmRequest(axios.post('/api/llm/ask', {
      question: question,
      images: images || [],
      model: model || null,
      ui_lang: uiLang
    }));
  }

  /**
   * Extract structured experiment-note data from image(s) using the vision model.
   * @param {string[]} images - base64-encoded images (no data: prefix)
   * @param {string} [model] - optional model override
   * @param {string} [language] - output language ('ja', 'en', or 'auto')
   * @param {string} [uiLang] - UI language ('ja' or 'en')
   * @returns {Promise<{data: Object, mouth_id: string, label: string, model: string, model_source: string}>}
   */
  // language: 'ja' | 'en' to have free-text fields written in that language,
  // or null/'auto' to keep the note's original language (default).
  extractFromImage(images, model, language, uiLang) {
    return llmRequest(axios.post('/api/llm/extract', {
      images: images || [],
      model: model || null,
      language: (language === 'ja' || language === 'en') ? language : null,
      ui_lang: uiLang
    }));
  }
  
}
