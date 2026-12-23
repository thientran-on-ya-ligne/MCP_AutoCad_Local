"""
Toi uu tinh toan lanh to

Co so: TCVN 2737:2023 (tai trong), TCVN 5574:2018 (ket cau BTCT)
"""

"""Nhap library va module"""
import pandas as pd
import numpy as np
import xlwings as xw
import optuna
from pathlib import Path
import pythoncom #chia luong
from concurrent.futures import ThreadPoolExecutor
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("thientran_is_calculating_lanh_to")


#%%
"""Chuyen ve folder dang duoc mo"""
base = Path(__file__).resolve().parent

#%%
"""Load file"""
excel_path = base / "Calcul_lanhto.xlsx"
input_sheet, input_anchor = "LoopAI", "A1"
output_sheet, output_anchor = "Results", "A1"

#%%
"""Khai bao gia tri vong lap"""
n_qmc = 2**4
n_tpe = 500
n_strup = 300      #so vong lap startup trials cho TPE
timeout_tpe = 600  #thoi gian toi da de xu li
sd_0 = 42

# Ham loss
w_bt, w_thep, w_ep = 0.3, 0.4, 0.3     # trong so do quan trong
alpha_thep = 1.05           # thep dat >= 1.05 x thep yeu cau
loss_error = 1e5            # gia tri tra ve khi khong tinh duoc


input_table = {
    "h_lt":      [100, 150, 200, 250, 300, 350],
    "h_goi":     [200, 250, 300],
    "mac_bt":    ["B15", "B20", "B22.5", "B25", "B30", "B35"],
    "mac_thep":  ["240T", "300V", "400V"],
    "d_thepdoc": [6, 8, 10, 12],
    "n_thepdoc": [2, 3, 4],
}

#%%
"""Khai bao cho vong lap"""
def optimized_lanhto(excel_path: str = str(excel_path),
                    output_path: str = str(base / "model_final.xlsx"),
                    n_trials: int = n_tpe,
                    timeout: int = timeout_tpe) -> dict:
    """Tối ưu lanh tô theo TCVN bằng Optuna và lưu kết quả ra Excel."""
    pythoncom.CoInitialize()
    app = xw.App(visible=False)
    app.display_alerts = False
    app.screen_updating = False
    wb = None
    
    """Excel mở liên tục trong vòng lặp tối ưu"""
    try:
        wb = app.books.open(excel_path)
        ws_in = wb.sheets[input_sheet]
        ws_out = wb.sheets[output_sheet]
    

        """Optuna"""
        cache = {}      #Tao cache de giam tai nguyen tinh toan    
        def optimize (trial):

            params = {k: trial.suggest_categorical(k, v) for k, v in input_table.items()}
            key = tuple(params.values())
            if key in cache:
                return cache[key]
            d_op = pd.DataFrame([params],index=pd.Index(["LT1"], name="Number"))
    
            """Goi excel va thay doi du lieu dau vao"""
            ws_in.range(input_anchor).expand().clear_contents()
            ws_in.range(input_anchor).options(index=True).value = d_op
            app.calculate()
            df_1 = ws_out.range(output_anchor).expand().options(pd.DataFrame, index=True).value
            am, ar, As, Att, Qs, Qtt = df_1["am"], df_1["ar"], df_1["As"], df_1["Att"], df_1["Qs"], df_1["Qtt"]
            """Loss_function"""
            try:
                """Chuan hoa truoc khi tinh loss"""
                am_log = np.log1p(am)
                ar_log = np.log1p(ar)
                # Qs_log = np.log1p(Qs)
                # Qtt_log = np.log1p(Qtt)
                # As_log = np.log1p(As)
                # Att_log = np.log1p(Att)
                
                """Tinh toan loss"""
                r_A = Att.iloc[0]/As.iloc[0]
                r_a = am_log.iloc[0]/ar_log.iloc[0]
                r_Q = Qtt.iloc[0]/Qs.iloc[0]
                g_bt   = am.iloc[0] / ar.iloc[0] - 1        
                g_thep = alpha_thep*Att.iloc[0] / As.iloc[0] - 1
                g_ep = Qtt.iloc[0] / Qs.iloc[0] - 1
                pen = max(0, g_bt) + max(0, g_thep) + max(0, g_ep)
                loss = (w_bt*(1-(r_a))**2 + w_thep*(1-(r_A))**2 + w_ep*(1-(r_Q))**2)/2 + 10*pen
                if loss != loss:
                    """them do doc tu am, ar de thoat vong loss error phang"""
                    cache[key] = loss_error + 100*(am.iloc[0] / ar.iloc[0] - 1)
                    return loss_error + 100*(am.iloc[0] / ar.iloc[0] - 1)
                # print("Loss:", loss)
                cache[key] = loss
                return loss
            except Exception:
                cache[key] = loss_error + 100*(am.iloc[0] / ar.iloc[0] - 1)
                return loss_error + 100*(am.iloc[0] / ar.iloc[0] - 1)
            return loss_error + 100*(am.iloc[0] / ar.iloc[0] - 1)
        optuna.logging.set_verbosity(optuna.logging.ERROR)
        study = optuna.create_study(direction="minimize", sampler=optuna.samplers.QMCSampler(seed=sd_0, scramble=True))
        study.optimize(optimize, n_trials = n_qmc, timeout = timeout)
        study.sampler = optuna.samplers.TPESampler(
            seed=sd_0,
            multivariate=True,
            n_startup_trials=n_strup,
            n_ei_candidates=48,
            )
        study.optimize(optimize, n_trials = n_trials, timeout = timeout)
        
        """Update"""
        best = study.best_params
        # print("Best parameters:", best)
        # print("Best value :", study.best_value)
        ws_in.range("B2").value = [best[k] for k in input_table]
        # ws_in.range("B2").value = best["h_lt"]
        # ws_in.range("C2").value = best["h_goi"]
        # ws_in.range("D2").value = best["mac_bt"]
        # ws_in.range("E2").value = best["mac_thep"]
        # ws_in.range("F2").value = best["d_thepdoc"]
        # ws_in.range("G2").value = best["n_thepdoc"]
        wb.app.calculate()
        wb.save(base / output_path)
        return {"best_params": best,
        "best_value": float(study.best_value),
        "output_path": output_path}
    
    finally:
        if wb is not None:
            wb.close()
        app.quit()
        pythoncom.CoUninitialize()

pool = ThreadPoolExecutor(max_workers=2)
jobs = {}

@mcp.tool()
def start_optimize(n_trials: int = n_tpe, timeout: int = timeout_tpe) -> str:
    """Bắt đầu tối ưu lanh tô ở chế độ nền, trả về job_id."""
    job_id = str(len(jobs) + 1)
    jobs[job_id] = pool.submit(optimized_lanhto, n_trials=n_trials, timeout=timeout)
    return job_id

@mcp.tool()
def get_result(job_id: str) -> dict:
    """Lấy trạng thái hoặc kết quả tối ưu theo job_id."""
    job = jobs[job_id]
    return job.result() if job.done() else {"status": "running"}
if __name__ == "__main__":
    mcp.run()

