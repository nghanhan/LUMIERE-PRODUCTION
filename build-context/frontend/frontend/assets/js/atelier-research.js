// Admin APIs enforce authorization. All values and comments use textContent.
export function mountResearch(root) {
  root.className = 'panel ad-research';
  root.innerHTML = `<div class="ad-titlebar"><div><h2 data-title>Thống kê AI</h2><p>Dữ liệu thật theo bộ lọc · Tối đa 5.000 lượt ảnh mỗi dataset.</p></div></div>
    <form class="toolbar ad-filters"><label>Từ ngày <input name="start" type="date"></label>
    <label>Đến hết ngày <input name="end" type="date"></label>
    <label>Loại <select name="category"><option value="">Tất cả</option><option value="1">Nhẫn</option>
    <option value="2">Dây chuyền</option><option value="3">Bông tai</option><option value="4">Vòng tay</option></select></label>
    <label>Model <input name="model" maxlength="160" placeholder="Tên model"></label><label>Trạng thái <select name="status">
    <option value="">Tất cả</option>${['queued','reserved','running','succeeded','failed','unknown','cancelled'].map(s=>`<option>${s}</option>`).join('')}</select></label>
    <button class="button button-dark">Lọc</button><button class="button button-outline" type="button" data-export>Xuất CSV</button></form>
    <p role="status" data-message></p>
    <div data-view="research">
      <div class="ad-dashboard-heading">
        <h3>Hiệu suất AI Atelier</h3>
        <p>Hoạt động tạo ảnh theo phạm vi dữ liệu đã lọc.</p>
      </div>

      <div class="ad-kpis ad-performance-kpis" data-kpis></div>

      <div class="ad-chart-grid ad-performance-charts">
        <section class="ad-chart-panel">
          <h3>Trạng thái tạo ảnh</h3>
          <div data-statuses></div>
        </section>

        <section class="ad-chart-panel">
          <h3>Phân bố theo loại trang sức</h3>
          <div data-categories></div>
        </section>
      </div>

      <section class="ad-chart-panel ad-similarity-overview">
        <h3>Mức độ tương đồng hình ảnh</h3>
        <div class="ad-kpis" data-similarity-kpis></div>
        <p class="ad-note" data-similarity-summary></p>
      </section>

      <details class="ad-technical ad-technical-resources">
        <summary>Tài nguyên AI và thông tin kỹ thuật</summary>

        <section class="ad-resource-section">
          <h3>Tài nguyên AI</h3>

          <p class="ad-note">
            Provider / model, token và chi phí được hiển thị theo từng đơn vị và cơ sở đo; ô thiếu không được xem là 0.
          </p>

          <p class="ad-note">
            Phạm vi content_ancestor: các lượt tạo nội dung tổ tiên duy nhất của ảnh đã lọc; thời gian hoặc model của lượt nội dung có thể nằm ngoài bộ lọc ảnh.
          </p>

          <div class="ad-table-wrap" role="region" aria-label="Tài nguyên AI" tabindex="0">
            <table class="ad-table" data-resources></table>
          </div>
        </section>

        <section class="ad-resource-section">
          <h3>Chi tiết tương đồng · Similarity / pHash</h3>

          <div class="ad-table-wrap" role="region" aria-label="Nhóm similarity" tabindex="0">
            <table class="ad-table" data-similarity></table>
          </div>

          <p class="ad-note">
            Các nhóm, ngưỡng và điểm similarity là kết quả API cung cấp.
          </p>
        </section>
      </details>
    </div>

    <div data-view="feedback" hidden>
      <div class="ad-dashboard-heading">
        <h3>Mức độ hài lòng của khách hàng</h3>
        <p>Thống kê đánh giá đối với hình ảnh thiết kế AI.</p>
      </div>

      <div class="ad-kpis ad-rating-kpis" data-rating-kpis></div>

      <section class="ad-chart-panel ad-rating-chart">
        <h3>Phân bố điểm đánh giá</h3>
        <div data-ratings></div>
      </section>

      <div class="ad-feedback-heading">
        <div>
          <h3>Phản hồi gần đây</h3>
          <p class="ad-note" data-feedback-note></p>
        </div>

        <label>
          Sắp xếp
          <select data-feedback-sort>
            <option value="newest">Mới nhất</option>
            <option value="highest">Điểm cao nhất</option>
            <option value="lowest">Điểm thấp nhất</option>
          </select>
        </label>
      </div>

      <div class="ad-feedback-grid" data-feedback></div>
    </div>
    <p class="ad-disclaimer">Rating phản ánh sự hài lòng, không phải độ chính xác ngữ nghĩa. pHash phản ánh độ giống hình ảnh, không phải chất lượng thiết kế. Chưa có đánh giá thủ công về tuân thủ thuộc tính.</p>`;
  const form = root.querySelector('form'), message = root.querySelector('[data-message]');
  const text=(parent,tag,value,className)=>{const el=document.createElement(tag);el.textContent=value??'Chưa có dữ liệu';if(className)el.className=className;parent.append(el);return el;};
  const states={queued:'Đang chờ',reserved:'Đã giữ lượt',running:'Đang xử lý',succeeded:'Thành công',failed:'Thất bại',unknown:'Chưa xác định',cancelled:'Đã hủy'};
  const metrics={input_tokens:'Token đầu vào',output_tokens:'Token đầu ra',total_tokens:'Tổng token',reasoning_tokens:'Token suy luận',neurons:'Neurons',estimated_cost:'Chi phí dự kiến',actual_cost:'Chi phí thực tế'};
  let controller = null, serial = 0;
  let feedbackRows = [];

  const decimal = new Intl.NumberFormat('vi-VN', {
    maximumFractionDigits: 2
  });

  function validNumber(value) {
    if (value == null || value === '') return null;

    if (
      typeof value !== 'number' &&
      typeof value !== 'string'
    ) return null;

    const number = Number(value);

    return Number.isFinite(number)
      ? number
      : null;
  }

  function percentage(value, total) {
    const count = validNumber(value);
    const denominator = validNumber(total);

    if (
      count == null ||
      denominator == null ||
      denominator <= 0 ||
      count < 0 ||
      count > denominator
    ) return null;

    return count / denominator * 100;
  }

  function formatPercent(value) {
    return value == null
      ? 'Chưa có dữ liệu'
      : `${decimal.format(value)}%`;
  }

  function formatDate(value) {
    if (!value) return 'Chưa có ngày đánh giá';

    const date = new Date(value);

    if (Number.isNaN(date.getTime()))
      return 'Chưa có ngày đánh giá';

    return new Intl.DateTimeFormat('vi-VN', {
      timeZone: 'Asia/Ho_Chi_Minh',
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23'
    }).format(date);
  }

  function validRating(value) {
    const rating = validNumber(value);

    return rating != null &&
      Number.isInteger(rating) &&
      rating >= 1 &&
      rating <= 5
        ? rating
        : null;
  }

  function setView(view){
    const selected=view==='feedback'?'feedback':'research';
    root.querySelector('[data-title]').textContent=selected==='feedback'?'Đánh giá khách hàng':'Thống kê AI';
    for(const panel of root.querySelectorAll('[data-view]'))panel.hidden=panel.dataset.view!==selected;
  }
  function query() {
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(form)) if (value) {
      if (key === 'start' || key === 'end') {
        const date = new Date(value+'T00:00:00+07:00');
        if (key === 'end') date.setUTCDate(date.getUTCDate()+1);
        params.set(key,date.toISOString());
      } else params.set(key,value);
    }
    return params;
  }
  function table(selector, headers, values) {
    const target = root.querySelector(selector); target.replaceChildren();
    const caption=document.createElement('caption');caption.textContent=target.hasAttribute('data-feedback')?'Phản hồi mới nhất trong dataset':target.hasAttribute('data-similarity')?'Các nhóm similarity từ API':'Tài nguyên theo provider / model';target.append(caption);
    const head = target.createTHead().insertRow();
    for (const label of headers) { const th=document.createElement('th'); th.textContent=label; th.scope='col';head.append(th); }
    const body = target.createTBody();
    if(!values.length){const cell=body.insertRow().insertCell();cell.colSpan=headers.length;cell.textContent='Chưa có dữ liệu theo bộ lọc đã chọn.';cell.className='ad-no-results';}
    for (const valuesRow of values) {
      const tr = body.insertRow();
      for (const value of valuesRow) tr.insertCell().textContent = value ?? 'Chưa có dữ liệu';
    }
  }
  function kpis(selector,values){
    const target=root.querySelector(selector);target.replaceChildren();
    for(const [label,value,note] of values){const item=text(target,'div','','ad-kpi');text(item,'span',label);text(item,'strong',value);if(note)text(item,'small',note);}
  }
  function chart(selector,entries,total) {
    const target = root.querySelector(selector);

    target.replaceChildren();

    if (!entries.length) {
      text(target,'p','Chưa có dữ liệu.','ad-note');
      return;
    }

    for (const [label,value] of entries) {
      const row = text(target,'div','','ad-metric-row');
      const heading = text(row,'div','','ad-metric-heading');

      text(heading,'span',label,'ad-bar-label');

      const number = validNumber(value);
      const percent = percentage(number,total);
      const numbers = text(heading,'div','','ad-metric-values');

      text(
        numbers,
        'strong',
        number == null ? 'Chưa có dữ liệu' : decimal.format(number)
      );

      text(
        numbers,
        'small',
        percent == null ? '—' : formatPercent(percent)
      );

      const track = text(row,'div','','ad-bar-track');
      track.setAttribute('aria-hidden','true');
      const bar = text(track,'span','','ad-bar');

      bar.style.width =
        `${percent == null ? 0 : Math.max(0,Math.min(100,percent))}%`;

      row.setAttribute(
        'aria-label',
        `${label}: ${number ?? 'Chưa có dữ liệu'}`
      );
    }
  }

  function renderStatusChart(data) {
    const target = root.querySelector('[data-statuses]');
    target.replaceChildren();

    const total = validNumber(data.total);
    const succeeded = validNumber(
      data.statuses ? data.statuses.succeeded ?? 0 : null
    );
    const successRate = percentage(succeeded,total);

    const wrapper = text(target,'div','','ad-donut-layout');
    const donut = text(wrapper,'div','','ad-donut');

    donut.style.setProperty(
      '--ad-donut-progress',
      `${successRate ?? 0}%`
    );
    donut.setAttribute('role','img');
    donut.setAttribute(
      'aria-label',
      `Tỷ lệ thành công: ${formatPercent(successRate)}`
    );

    const center = text(donut,'div','','ad-donut-center');
    text(
      center,
      'strong',
      successRate == null ? '—' : formatPercent(successRate)
    );
    text(center,'span','Thành công');

    const legend = text(wrapper,'div','','ad-donut-legend');

    for (const [key,value] of Object.entries(data.statuses || {})) {
      const item = text(legend,'div','','ad-donut-legend-row');
      const dot = text(item,'span','','ad-legend-dot');
      dot.dataset.status = key;
      text(item,'span',states[key] || key);
      text(item,'strong',value == null ? '—' : value);
    }

    if (successRate == null) {
      text(legend,'p','Chưa đủ dữ liệu để tính tỷ lệ thành công.','ad-note');
    }
  }

  function renderFeedback() {
    const target = root.querySelector('[data-feedback]');
    const sort = root.querySelector('[data-feedback-sort]').value;
    target.replaceChildren();
    const rows = [...feedbackRows];

    const timestamp = row => {
      const time = Date.parse(row.feedback_at || '');
      return Number.isFinite(time) ? time : -Infinity;
    };

    rows.sort((a,b) => {
      if (sort === 'highest') {
        return (validRating(b.rating) ?? -1) -
          (validRating(a.rating) ?? -1) ||
          (timestamp(b) - timestamp(a)) || 0;
      }
      if (sort === 'lowest') {
        return (validRating(a.rating) ?? 6) -
          (validRating(b.rating) ?? 6) ||
          (timestamp(b) - timestamp(a)) || 0;
      }
      return (timestamp(b) - timestamp(a)) || 0;
    });

    if (!rows.length) {
      text(target,'p','Chưa có phản hồi theo bộ lọc đã chọn.','ad-feedback-empty');
      return;
    }

    for (const row of rows) {
      const card = text(target,'article','','ad-feedback-card');
      const heading = text(card,'header','','ad-feedback-card-header');
      const avatar = text(heading,'span','◇','ad-feedback-avatar');
      avatar.setAttribute('aria-hidden','true');
      const info = text(heading,'div','','ad-feedback-info');

      text(info,'h4',row.category || 'Thiết kế riêng');
      text(
        info,
        'small',
        row.image_version != null
          ? `Phiên bản ${row.image_version} · Khách hàng ẩn danh`
          : 'Khách hàng ẩn danh'
      );

      const rating = validRating(row.rating);
      const stars = text(
        heading,
        'span',
        rating == null
          ? 'Chưa có điểm'
          : '★'.repeat(rating) + '☆'.repeat(5-rating),
        'ad-feedback-stars'
      );
      stars.setAttribute(
        'aria-label',
        rating == null ? 'Chưa có điểm đánh giá' : `${rating} trên 5 sao`
      );

      const comment = typeof row.comment === 'string' ? row.comment.trim() : '';
      const paragraph = text(
        card,
        'p',
        comment || 'Khách hàng không để lại bình luận.',
        'ad-feedback-comment'
      );
      if (!comment) paragraph.classList.add('is-empty-comment');

      const footer = text(card,'footer','','ad-feedback-footer');
      text(footer,'time',formatDate(row.feedback_at));

      if (row.run_id != null) {
        const detail = text(card,'details','','ad-feedback-detail');
        text(detail,'summary','Chi tiết đánh giá');
        text(detail,'small','Mã lượt xử lý ẩn danh');
        text(detail,'p',String(row.run_id),'ad-feedback-run');
      }
    }
  }

  root.querySelector('[data-feedback-sort]').addEventListener('change',renderFeedback);
  function display(data) {
    const total = validNumber(data.total);
    const succeeded = validNumber(
      data.statuses ? data.statuses.succeeded ?? 0 : null
    );
    const failed = validNumber(
      data.statuses ? data.statuses.failed ?? 0 : null
    );
    const successRate = percentage(succeeded,total);
    const failureRate = percentage(failed,total);
    const latency = validNumber(data.average_latency_ms);

    kpis('[data-kpis]',[
      ['Tổng lượt tạo ảnh',total,'Theo bộ lọc hiện tại'],
      [
        'Tỷ lệ thành công',
        formatPercent(successRate),
        succeeded != null && total != null
          ? `${succeeded}/${total} lượt thành công`
          : 'Chưa đủ dữ liệu'
      ],
      [
        'Thời gian trung bình',
        latency == null ? null : `${decimal.format(latency/1000)} giây`,
        data.latency_samples == null
          ? 'Chưa có số mẫu'
          : `${data.latency_samples} mẫu thời gian hợp lệ`
      ],
      [
        'Lượt thất bại',
        failed,
        failureRate == null
          ? 'Chưa đủ dữ liệu'
          : `${formatPercent(failureRate)} tổng số lượt`
      ]
    ]);

    renderStatusChart(data);

    chart(
      '[data-categories]',
      Object.entries(data.categories || {})
        .sort((a,b) => Number(b[1])-Number(a[1])),
      total
    );

    const similarityGroups = data.similarity_groups || [];
    const similarityAverage = similarityGroups.length === 1
      ? validNumber(similarityGroups[0].average_similarity_percent)
      : null;

    kpis('[data-similarity-kpis]',[
      ['Ảnh trùng chính xác',data.exact_duplicates],
      ['Ảnh gần trùng',data.near_duplicates],
      [
        'Tương đồng trung bình',
        similarityAverage != null
          ? formatPercent(similarityAverage)
          : similarityGroups.length > 1
            ? 'Nhiều nhóm'
            : 'Chưa có dữ liệu'
      ]
    ]);

    root.querySelector('[data-similarity-summary]').textContent =
      `Mẫu so sánh: ${data.similarity_samples ?? 'Chưa có dữ liệu'}.` +
      (similarityGroups.length > 1
        ? ' Xem từng nhóm trong thông tin kỹ thuật.'
        : '');

    const rated = validNumber(data.rated);
    const averageRating = validNumber(data.average_rating);
    const ratedPercent = percentage(rated,total);

    kpis('[data-rating-kpis]',[
      [
        'Điểm trung bình',
        averageRating == null ? null : `${decimal.format(averageRating)} / 5`,
        'Mức độ hài lòng của khách hàng'
      ],
      ['Lượt đánh giá',rated,'Phản hồi đã ghi nhận'],
      [
        'Tỷ lệ lượt ảnh được đánh giá',
        formatPercent(ratedPercent),
        rated != null && total != null
          ? `${rated} trên ${total} lượt ảnh`
          : 'Chưa đủ dữ liệu'
      ]
    ]);

    if (averageRating != null) {
      const ratingKpi = root.querySelector('[data-rating-kpis] .ad-kpi');
      const rounded = Math.max(0,Math.min(5,Math.round(averageRating)));
      const stars = text(
        ratingKpi,
        'div',
        '★'.repeat(rounded) + '☆'.repeat(5-rounded),
        'ad-rating-summary-stars'
      );
      stars.setAttribute('aria-hidden','true');
    }

    chart(
      '[data-ratings]',
      [5,4,3,2,1].map(star => [
        `${star} ★`,
        data.rating_distribution
          ? data.rating_distribution[String(star)] ?? 0
          : null
      ]),
      rated
    );

    table(
      '[data-similarity]',
      ['Thuật toán','Phiên bản','Ngưỡng (%)','Mẫu','Similarity trung bình (%)'],
      similarityGroups.map(g => [
        g.algorithm,
        g.version,
        g.threshold_percent,
        g.samples,
        g.average_similarity_percent
      ])
    );

    table(
      '[data-resources]',
      ['Phạm vi','Provider / model','Đơn vị','Cơ sở đo (basis)','Tổng','Mẫu','Thiếu','Tiền tệ'],
      (data.resources || []).map(r => [
        r.scope,
        [r.provider,r.model].filter(Boolean).join(' / ') || null,
        metrics[r.metric] || r.metric,
        r.basis,
        r.sum,
        r.samples,
        r.missing,
        r.currency
      ])
    );

    root.querySelector('[data-feedback-note]').textContent =
      `Hiển thị tối đa ${data.feedback_limit ?? 'Chưa xác định'} phản hồi mới nhất trong dữ liệu đã lọc.` +
      (data.feedback_has_more
        ? ' Còn phản hồi khác; thu hẹp bộ lọc để xem.'
        : '');

    feedbackRows = Array.isArray(data.feedback) ? data.feedback : [];
    renderFeedback();
  }
  async function load(exporting=false) {
    controller?.abort(); controller = new AbortController(); const ticket=++serial;
    message.textContent='Đang tải…';
    try {
      const actor = await window.LUMIERE_API.me();
      if(ticket!==serial)return;
      if (actor.role !== 'admin') throw Error('Chỉ Admin được truy cập Research.');
      const response = await fetch(window.LUMIERE_API.base+'/admin/atelier/research'+(exporting?'/export.csv':'')+'?'+query(),
        {credentials:'include',cache:'no-store',signal:controller.signal});
      if (!response.ok) throw Error(response.status===422?'Bộ lọc không hợp lệ hoặc vượt 5.000 ảnh; hãy thu hẹp khoảng dữ liệu.':'Không thể tải dữ liệu Research.');
      if (exporting) {
        const blob=await response.blob(); if(ticket!==serial)return;
        const url=URL.createObjectURL(blob), link=document.createElement('a');
        link.href=url;link.download='atelier-research.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        message.textContent='Đã xuất CSV.'; return;
      }
      const data=await response.json(); if(ticket!==serial)return;
      message.textContent=data.empty?'Chưa có dữ liệu.':'Dữ liệu theo bộ lọc đã chọn.';
      display(data);
    } catch(error) {if(ticket===serial && error.name!=='AbortError') message.textContent=error.message;}
  }
  form.onsubmit=event=>{event.preventDefault();if(form.reportValidity())load();};
  root.querySelector('[data-export]').onclick=()=>load(true);
  window.addEventListener('pagehide',()=>{serial++;controller?.abort();},{once:true});
  load();
  return {setView};
}
