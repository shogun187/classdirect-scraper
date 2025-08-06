import pandas as pd

def split_excel(input_file, output_prefix, rows_per_file=1000):
    # Read the Excel file.
    # If your input file already has a header that you want to replace,
    # set header=0 and then rename the first column.
    # Otherwise, if there is no header, use header=None.
    df = pd.read_excel(input_file, header=0)  # adjust header if needed

    # Rename the first column header to "links"
    # This will force cell A1 to be "links" in each output file.
    original_columns = df.columns.tolist()
    if original_columns:
        original_columns[0] = "links"
    df.columns = original_columns

    # Determine total rows and the number of chunks needed.
    total_rows = len(df)
    num_chunks = (total_rows + rows_per_file - 1) // rows_per_file  # ceiling division

    # Iterate over each chunk and write to a new Excel file.
    for i in range(num_chunks):
        start_index = i * rows_per_file
        end_index = min(start_index + rows_per_file, total_rows)
        df_chunk = df.iloc[start_index:end_index]
        output_file = f"{output_prefix}_{i+1}.xlsx"
        df_chunk.to_excel(output_file, index=False)
        print(f"Created file: {output_file}")

if __name__ == "__main__":
    # Set the path to your input file and desired output prefix.
    input_file = "LRV_list.xlsx"      # Your input Excel file
    output_prefix = "lrv"       # Prefix for output files
    split_excel(input_file, output_prefix)